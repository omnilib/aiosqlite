# Copyright Amethyst Reese
# Licensed under the MIT license

import sqlite3
import sys
import warnings
from unittest import IsolatedAsyncioTestCase

import aiosqlite
from aiosqlite.context import Result


class Pause:
    def __init__(self, value):
        self.value = value

    def __await__(self):
        return (yield self.value)


class ResultTest(IsolatedAsyncioTestCase):
    def test_send_delegates_values_and_return(self):
        marker, reply, value = object(), object(), object()
        received = []

        async def operation():
            received.append(await Pause(marker))
            return value

        result = Result(operation())
        self.addCleanup(result.close)
        self.assertIs(result.send(None), marker)
        with self.assertRaises(StopIteration) as caught:
            result.send(reply)
        self.assertIs(caught.exception.value, value)
        self.assertEqual(received, [reply])

    def test_throw_delegates_all_argument_forms(self):
        for form in (1, 2, 3):
            with self.subTest(form=form):
                marker, recovered = object(), object()
                error = ValueError("injected")
                seen = []
                finalized = []

                async def operation(
                    marker=marker, seen=seen, recovered=recovered, finalized=finalized
                ):
                    try:
                        await Pause(marker)
                    except ValueError as exc:
                        seen.append(exc)
                        seen.append(exc.__traceback__)
                        return recovered
                    finally:
                        finalized.append(True)

                result = Result(operation())
                self.addCleanup(result.close)
                self.assertIs(result.send(None), marker)
                try:
                    raise error
                except ValueError:
                    traceback = error.__traceback__
                error.__traceback__ = None

                # Native coroutine.throw's legacy forms warn on Python 3.12+.
                with warnings.catch_warnings(record=True) as recorded:
                    warnings.simplefilter("always", DeprecationWarning)
                    with self.assertRaises(StopIteration) as caught:
                        if form == 1:
                            result.throw(error)
                        elif form == 2:
                            result.throw(ValueError, error)
                        else:
                            result.throw(ValueError, error, traceback)
                self.assertIs(caught.exception.value, recovered)
                self.assertIs(seen[0], error)
                if form == 3:
                    chain = []
                    current = seen[1]
                    while current is not None:
                        chain.append(current)
                        current = current.tb_next
                    self.assertIn(traceback, chain)
                self.assertEqual(finalized, [True])
                self.assertEqual(
                    [item.category for item in recorded],
                    (
                        [DeprecationWarning]
                        if form > 1 and sys.version_info >= (3, 12)
                        else []
                    ),
                )

    def test_throw_propagates_unhandled_exception(self):
        marker = object()
        error = LookupError("unhandled")

        async def operation():
            await Pause(marker)

        result = Result(operation())
        self.addCleanup(result.close)
        self.assertIs(result.send(None), marker)
        with self.assertRaises(LookupError) as caught:
            result.throw(error)
        self.assertIs(caught.exception, error)

    def test_close_finalizes_suspended_coroutine(self):
        marker = object()
        finalized = []

        async def operation():
            try:
                await Pause(marker)
            finally:
                finalized.append(True)

        result = Result(operation())
        self.addCleanup(result.close)
        self.assertIs(result.send(None), marker)
        self.assertIsNone(result.close())
        self.assertEqual(finalized, [True])
        result.close()
        self.assertEqual(finalized, [True])

    async def test_await_returns_coroutine_value(self):
        value = object()

        async def operation():
            return value

        self.assertIs(await Result(operation()), value)

    async def test_non_cursor_context_returns_value_without_closing(self):
        class Value:
            closed = False

            async def close(self):
                self.closed = True

        value = Value()

        async def operation():
            return value

        async with Result(operation()) as entered:
            self.assertIs(entered, value)
        self.assertFalse(value.closed)

    async def test_context_does_not_suppress_body_exception(self):
        value = object()
        error = ValueError("body failed")

        async def operation():
            return value

        with self.assertRaises(ValueError) as caught:
            async with Result(operation()) as entered:
                self.assertIs(entered, value)
                raise error
        self.assertIs(caught.exception, error)

    async def test_context_propagates_coroutine_exception(self):
        error = ValueError("entry failed")

        async def operation():
            raise error

        with self.assertRaises(ValueError) as caught:
            async with Result(operation()):
                self.fail("context body must not run")
        self.assertIs(caught.exception, error)

    async def test_cursor_context_closes_on_normal_and_exceptional_exit(self):
        async with aiosqlite.connect(":memory:") as db:
            for fail in (False, True):
                with self.subTest(fail=fail):
                    error = ValueError("cursor body failed")
                    result = db.execute("select 42")
                    if fail:
                        with self.assertRaises(ValueError) as caught:
                            async with result as cursor:
                                self.assertEqual(await cursor.fetchone(), (42,))
                                raise error
                        self.assertIs(caught.exception, error)
                    else:
                        async with result as cursor:
                            self.assertEqual(await cursor.fetchone(), (42,))
                    with self.assertRaises(sqlite3.ProgrammingError):
                        await cursor.fetchone()
                    async with db.execute("select 43") as usable:
                        self.assertEqual(await usable.fetchone(), (43,))
