# 社区电台播出与回看服务 V1

社区资讯节目的录音组交来口播 WAV，编辑定稿，导播将确定的稿件编入播单并派送给独立播出机。制作者在收班时按实际听到的顺序核对口播和停播位置。服务以确定性帧钟执行节目，适合在本地演练导播与播出机之间的交接。

## 运行

需要 Python 3.11，只使用标准库。项目根目录运行完整回归和当天演练。

```sh
python3 -B check_project.py
python3 -B -m tests.test_workflow
```

`check_project.py` 由运行平台提供。独立导出的源码也可使用 `python3 -B -m unittest discover -s tests -t .` 运行整套测试。演练在测试临时目录创建两库，按 `samples/workday.json` 生成有限 PCM 输入，启动两个仅监听本机的 HTTP 服务。它比较手算帧边界、实际履历和取回的原 WAV。断言失败时以非零状态退出。

手工运行时，在两个终端分别启动服务。把两个数据库路径指向本项目的可写目录或测试临时目录，并为两边使用不同文件。对同一路径重复启动会沿用已保存的数据。

```sh
python3 -B -m radio.control.http playout --db playout.sqlite3 --port 8766
python3 -B -m radio.control.http director --db director.sqlite3 --port 8765 --playout-port 8766
```

## 一天的请求顺序

1. 编辑向导播端上传 A、B 两段 8000 Hz 整数 PCM WAV。录音完整时分别入册为 8000、12000 帧。
2. 编辑按 A、B 定稿，得到单元起点 0、8000 和全长 20000。随后可重排草稿或另行定稿。
3. 导播用定稿号编列播单。若有两条同长稿件，预计起点为 0、20000。
4. 导播指定条目和派播号。服务先保存待确认绑定，再发送确切定稿及其原 WAV。
5. 播出机独立验收并提交实例和接纳结果。导播失答后可按原派播号和条目重投。
6. 向播出机推进实例帧钟。9000 帧后 B 已开始，累计 20000 帧后两段播完。
7. 对另一实例在 A 播出中请求停播，再推进到 A 的结束边界。实例在 8000 帧收口。
8. 制作者在导播端读取实播履历，区分实际开始、已完成和未开始的单元。
9. 正常完播时查询 7999 和 8000，分别得到 A 的末帧和 B 的首帧。停播实例的 8000 帧查询返回 404。

## 导播端 API

除 WAV 上传和下载外，请求和响应使用 UTF-8 JSON。所有 ID 都是非空字符串。路径中的用户指定 ID 按单个 URL 路径段编码。各 `units` 数组项形如 `{"unit_id":"A","asset_id":"素材号"}`。

| 方法和路径 | 输入及结果 |
|---|---|
| `POST /assets` | 原始 PCM WAV 字节。201 返回 `asset_id`、帧数、采样率、声道数、样本位宽及 `wave_url`。 |
| `GET /assets` | 返回已入册素材的描述。 |
| `GET /assets/{id}` | 返回素材描述。 |
| `GET /assets/{id}/wave` | 返回原始 WAV 字节，媒体类型为 `audio/wav`。 |
| `PUT /programs/{id}/draft` | 输入 `units`，保存并返回当前草稿。 |
| `GET /programs/{id}/draft` | 返回当前草稿。 |
| `POST /programs/{id}/revisions` | 输入 `units`，201 返回 `revision_id`、`program_id`、各段 `start_frame` 和 `frames` 及 `total_frames`。 |
| `GET /revisions/{id}` | 按确定的稿号读取定稿。 |
| `POST /rundowns` | 输入 `revision_ids`。201 返回 `rundown_id`、条目 `entry_id`、对应定稿、预计起点及总帧数。 |
| `GET /rundowns/{id}` | 读取原播单和固定条目。 |
| `POST /dispatches` | 输入 `dispatch_id`、`entry_id`。200 返回 `confirmed` 回执和 `airing_id`，失答或不能核认时 202 返回 `pending`。 |
| `GET /dispatches/{id}` | 读取服务已知的派播结果，待确认时 `airing_id` 为空。 |
| `GET /airings/{id}/airlog` | 返回实播状态、帧位置和按开播序号排列的 `actuals`。在播段 `end_frame` 为空。终态附 `closeout`。 |
| `GET /airings/{id}/replay?frame=8000` | 返回命中单元、原定稿、实际起止帧、素材号、素材内帧偏移及原 WAV 地址。 |

## 播出机 API

| 方法和路径 | 输入及结果 |
|---|---|
| `POST /acceptances` | 导播端口发送 `dispatch_id`、`entry_id`、完整 `revision` 和 `assets`。`assets` 是素材号到 Base64 原 WAV 的对象。返回固定接纳回执。 |
| `POST /airings/{id}/advance` | 输入 `frames`，返回本次 `start` 和 `finish` 事件、实例帧位置和状态。 |
| `POST /airings/{id}/stop` | 输入 `{}`。在播时登记段尾停播，开播前在帧 0 停播。已收口实例返回原终态。 |
| `GET /airings/{id}/snapshot` | 返回同一读事务中的固定稿、实例进度和实际事实，供导播端回看读取。 |

## 数据与故障边界

- 一帧包含同一采样时刻的所有声道。支持常规 RIFF/WAVE 整数 PCM，样本为 8、16、24 或 32 位。容器长度、块边界及奇数块填充须完整。用 PCM 数据区实有字节数和帧宽求帧数。坏格式、截断、错误采样率或不完整帧返回 400，目录保持原状。
- 定稿内 ID 重复或同节目跨稿复用 ID 绑定不同录音返回 409。未知素材或稿件返回 404。草稿、绑定、定稿和素材引用随定稿一起提交。内部素材清理只可清理无定稿引用的记录。播单有任一未知定稿时整张拒绝。
- 派播号绑定条目和确切定稿。异参重投返回 409。播出机缺件或包与稿件不符返回 400，首次接纳没有留下可播实例。已接纳的实例保存自己的 WAV 快照，可以在导播端离线时继续推进。
- 推进、实播事件和停播使用播出机本地事务。非整数、布尔值、缺值或负推进量返回 400。零推进返回空事件。空稿在首次正量推进时以零帧完播。零帧单元依次留下同帧起止记录。达到边界时即使本次预算恰好用尽，后继也在该帧开始，段尾停播和稿尾会先收口。
- 回看索引从终态实播快照生成并复用。正长度实际区间左闭右开，偏移为查询帧减实际起点。零帧段没有可回听坐标。未终态回听返回 409，未知实例或未命中实播区间返回 404。回听中的 `wave_url` 指向所命中实际口播的完整原素材。
