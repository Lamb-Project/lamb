"""Exercise the application lifespan without a remote provider or a real school."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
import pytest


@pytest.fixture
def school(tmp_path, monkeypatch):
    import main
    from creator_interface import main as creator
    from lamb import migrations, modules, private_storage, storage_lifecycle
    from lamb.aac import frontend
    from lamb.modules.file_evaluation import migrations as assessment
    from lamb.moodle import storage

    app, db = FastAPI(), Mock()
    runner = Mock()
    monkeypatch.setattr(main, "LambDatabaseManager", Mock(return_value=db))
    monkeypatch.setattr(private_storage, "data_root", lambda: tmp_path)
    monkeypatch.setattr(storage, "remove_retired_course_copies", Mock())
    monkeypatch.setattr(migrations, "MigrationRunner", Mock(return_value=runner))
    monkeypatch.setattr(frontend, "get_mailbox", Mock())
    monkeypatch.setattr(main, "discover_modules", Mock())
    monkeypatch.setattr(modules, "get_all_modules", lambda: [SimpleNamespace(name="sample")])
    monkeypatch.setattr(main, "install_module_schema", Mock())
    monkeypatch.setattr(assessment, "repair_file_eval_schema_if_needed", Mock())
    monkeypatch.setattr(assessment, "ensure_mod_file_eval_student_name_column", Mock())
    monkeypatch.setattr(creator, "_news_refresh_task", None)
    monkeypatch.setattr(creator, "refresh_news_cache_background", AsyncMock())
    monkeypatch.setattr(storage_lifecycle, "cleanup_loop", lambda root, db: asyncio.Event().wait())
    monkeypatch.setenv("DB_MAINTENANCE_ENABLED", "true")
    monkeypatch.setenv("DB_CHECKPOINT_CRON", "*/30")
    for name in ("DB_OPTIMIZE_HOUR", "DB_OPTIMIZE_MINUTE", "DB_VACUUM_DAY",
                 "DB_VACUUM_HOUR", "DB_VACUUM_MINUTE"):
        monkeypatch.delenv(name, raising=False)
    return app, main, creator, db, runner


async def release_strays(app, creator):
    # A failing regression must not affect the next test's event loop.
    tasks = list(getattr(app.state, "db_maintenance_tasks", ()))
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await creator.stop_news_cache_refresh_loop()


@pytest.mark.asyncio
@pytest.mark.parametrize("maintenance", [False, True])
@pytest.mark.parametrize("exit_mode", ["normal", "error", "cancel"])
async def test_all_owned_tasks_finish_before_exit(school, monkeypatch, maintenance, exit_mode):
    app, main, creator, db, runner = school
    monkeypatch.setenv("DB_MAINTENANCE_ENABLED", str(maintenance))
    tasks = []

    async def serve():
        async with main.lifespan(app):
            await asyncio.sleep(0)
            runner.apply_all.assert_called_once_with()
            db.get_connection.return_value.close.assert_called_once_with()
            main.install_module_schema.assert_called_once()
            creator.refresh_news_cache_background.assert_awaited_once()
            storage = [t for t in asyncio.all_tasks() if t.get_name() == "private_storage_cleanup"]
            assert len(storage) == 1
            background = list(getattr(app.state, "db_maintenance_tasks", ()))
            assert len(background) == (3 if maintenance else 0)
            tasks.extend([*storage, *background, creator._news_refresh_task])
            assert all(t is not None and not t.done() for t in tasks)
            if exit_mode == "error":
                raise RuntimeError("interrupted during service")
            if exit_mode == "cancel":
                asyncio.current_task().cancel()
                await asyncio.sleep(0)

    try:
        if exit_mode == "normal":
            await asyncio.create_task(serve())
        elif exit_mode == "error":
            with pytest.raises(RuntimeError, match="interrupted during service"):
                await asyncio.create_task(serve())
        else:
            with pytest.raises(asyncio.CancelledError):
                await asyncio.create_task(serve())
        assert not [task.get_name() for task in tasks if not task.done()]
        assert creator._news_refresh_task is None
    finally:
        await release_strays(app, creator)


@pytest.mark.asyncio
async def test_startup_error_after_job_creation_releases_started_jobs(school, monkeypatch):
    from lamb import storage_lifecycle

    app, main, creator, _, _ = school
    monkeypatch.setattr(storage_lifecycle, "cleanup_loop", Mock(side_effect=RuntimeError("storage unavailable")))
    try:
        with pytest.raises(RuntimeError, match="storage unavailable"):
            async with main.lifespan(app):
                pytest.fail("A failed startup must not serve requests")
        assert all(t.done() for t in app.state.db_maintenance_tasks)
        assert creator._news_refresh_task is None
    finally:
        await release_strays(app, creator)


@pytest.mark.asyncio
async def test_failed_migration_never_starts_workers(school):
    app, main, creator, _, runner = school
    runner.apply_all.side_effect = RuntimeError("migration stopped")
    with pytest.raises(RuntimeError, match="migration stopped"):
        async with main.lifespan(app):
            pytest.fail("A failed migration must not serve requests")
    main.discover_modules.assert_not_called()
    creator.refresh_news_cache_background.assert_not_awaited()
    assert creator._news_refresh_task is None
    assert not getattr(app.state, "db_maintenance_tasks", [])


@pytest.mark.asyncio
async def test_missing_assessment_database_stops_startup_before_launch(school):
    app, main, creator, db, _ = school
    db.get_connection.return_value = None
    with pytest.raises(RuntimeError, match="Cannot verify assessment storage"):
        async with main.lifespan(app):
            pytest.fail("The assessment database must be available before serving")
    main.install_module_schema.assert_not_called()
    creator.refresh_news_cache_background.assert_not_awaited()
    assert creator._news_refresh_task is None


@pytest.mark.asyncio
async def test_partially_started_optional_jobs_are_stopped_even_if_legacy_shutdown_fails(school, monkeypatch):
    app, main, creator, _, _ = school
    scheduler = app.state.db_maintenance_scheduler = Mock()
    scheduler.shutdown.side_effect = RuntimeError("scheduler already closed")
    launched = []

    def start(coro, *, name):
        if name == "db_daily_optimize_loop":
            coro.close()
            raise RuntimeError("no second worker")
        task = asyncio.create_task(coro, name=name)
        launched.append(task)
        return task

    # Only the application's task factory is affected. The test loop remains untouched.
    local = SimpleNamespace(create_task=start, sleep=asyncio.sleep, to_thread=asyncio.to_thread,
                            gather=asyncio.gather, CancelledError=asyncio.CancelledError)
    monkeypatch.setattr(main, "asyncio", local)
    monkeypatch.setenv("DB_CHECKPOINT_CRON", "15")
    try:
        async with main.lifespan(app):
            await asyncio.sleep(0)
            assert [task.get_name() for task in launched] == ["db_checkpoint_loop", "private_storage_cleanup"]
        scheduler.shutdown.assert_called_once_with(wait=False)
        assert all(task.done() for task in launched)
        assert creator._news_refresh_task is None
    finally:
        for task in launched:
            task.cancel()
        await asyncio.gather(*launched, return_exceptions=True)
        await release_strays(app, creator)
