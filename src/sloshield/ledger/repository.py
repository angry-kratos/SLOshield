from __future__ import annotations

import asyncio
import queue
import sqlite3
import threading
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import InvalidStateError
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, TypeVar, cast

T = TypeVar("T")


@dataclass(slots=True)
class _Command(Generic[T]):
    operation: Callable[[sqlite3.Connection], T]
    result: Future[T]


@dataclass(slots=True)
class _Stop:
    result: Future[None]


class SQLiteWorker:
    """One thread with exclusive lifetime ownership of one SQLite connection."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._commands: queue.Queue[_Command[object] | _Stop] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._startup: Future[None] | None = None
        self._closing = False

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    async def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("SQLite worker has already been started")
        self._closing = False
        self._commands = queue.Queue()
        startup: Future[None] = Future()
        self._startup = startup
        self._thread = threading.Thread(
            target=self._run,
            name="sloshield-sqlite-owner",
            daemon=False,
        )
        self._thread.start()
        await self._await_owned(startup)

    async def execute(self, operation: Callable[[sqlite3.Connection], T]) -> T:
        if not self.running or self._closing:
            raise RuntimeError("SQLite worker is not accepting commands")
        result: Future[T] = Future()
        self._commands.put(
            cast(_Command[object], _Command(operation=operation, result=result))
        )
        return await self._await_owned(result)

    async def close(self) -> None:
        thread = self._thread
        if thread is None:
            return
        if thread.is_alive() and not self._closing:
            self._closing = True
            result: Future[None] = Future()
            self._commands.put(_Stop(result))
            await self._await_owned(result)
        await asyncio.to_thread(thread.join)
        self._thread = None

    @staticmethod
    async def _await_owned(future: Future[T]) -> T:
        wrapped = asyncio.wrap_future(future)
        try:
            return await asyncio.shield(wrapped)
        except asyncio.CancelledError as cancellation:
            while not wrapped.done():
                try:
                    await asyncio.shield(wrapped)
                except asyncio.CancelledError:
                    continue
            wrapped.result()
            raise cancellation

    def _run(self) -> None:
        startup = self._startup
        if startup is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self._path, isolation_level=None)
            connection.row_factory = sqlite3.Row
        except BaseException as error:
            startup.set_exception(error)
            return
        startup.set_result(None)

        while True:
            command = self._commands.get()
            if isinstance(command, _Stop):
                try:
                    connection.close()
                except BaseException as error:
                    self._set_exception(command.result, error)
                else:
                    self._set_result(command.result, None)
                return
            try:
                value = command.operation(connection)
            except BaseException as error:
                self._set_exception(command.result, error)
            else:
                self._set_result(command.result, value)

    @staticmethod
    def _set_result(future: Future[T], value: T) -> None:
        try:
            future.set_result(value)
        except InvalidStateError:
            return

    @staticmethod
    def _set_exception(future: Future[T], error: BaseException) -> None:
        try:
            future.set_exception(error)
        except InvalidStateError:
            return
