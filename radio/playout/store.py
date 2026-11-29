import json
import sqlite3
from contextlib import contextmanager


class RadioError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def require_identifier(value):
    if not isinstance(value, str) or not value.strip():
        raise RadioError(400, 'invalid_identifier')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as error:
        raise RadioError(400, 'invalid_identifier') from error
    return value


def require_object(value, *fields):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise RadioError(400, 'invalid_fields')
    return value


def dump_json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'))


@contextmanager
def connect_database(path):
    connection = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        yield connection
    finally:
        connection.close()


@contextmanager
def sqlite_transaction(connection, *, write=False):
    connection.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
    try:
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


class PlayoutStore:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connect(self):
        with connect_database(self.path) as connection:
            yield connection

    @contextmanager
    def transaction(self, *, write=False):
        with self.connect() as connection, sqlite_transaction(connection, write=write):
            yield connection
