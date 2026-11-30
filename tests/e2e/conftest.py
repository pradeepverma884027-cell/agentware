"""Pytest configuration and shared opaque-box transport/isolation fixtures."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Generator

import httpx
import pytest

from fixtures.api_helpers import get_first_account_id

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"


def _backend_base_url() -> str:
    return (
        os.environ.get("E2E_BASE_URL")
        or os.environ.get("E2E_BACKEND_URL")
        or "http://127.0.0.1:8000"
    ).rstrip("/")


def _frontend_base_url() -> str:
    return os.environ.get("E2E_FRONTEND_URL", "http://localhost:5173").rstrip("/")


def _auth_token() -> str:
    return os.environ.get("E2E_AUTH_TOKEN", "demo-token")


def _use_testclient() -> bool:
    return os.environ.get("E2E_USE_TESTCLIENT", "0") == "1"


def _skip_frontend() -> bool:
    return os.environ.get("E2E_SKIP_FRONTEND", "0") == "1"


def _remote_only() -> bool:
    return os.environ.get("E2E_REMOTE_ONLY", "0") == "1"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _load_testclient_app(db_path: Path):
    """Import FastAPI app once per session with a temp SQLite DB (only for E2E_USE_TESTCLIENT=1).

    Note: Used strictly by the session-scoped `_testclient_session_bundle`. Never called
    while `api_client` is active; `isolated_api_client` uses an isolated `uvicorn`
    subprocess (or `app.dependency_overrides` fallback) without mutating `sys.modules`.
    """
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    backend_str = str(BACKEND_DIR)
    if backend_str not in sys.path:
        sys.path.insert(0, backend_str)

    # Clear cached app modules so the session TestClient binds to the requested temp DB
    for mod_name in list(sys.modules.keys()):
        if mod_name == "app" or mod_name.startswith("app."):
            if mod_name == "app.core.database":
                mod = sys.modules.get(mod_name)
                if mod is not None and hasattr(mod, "engine"):
                    mod.engine.dispose()
            sys.modules.pop(mod_name, None)

    from fastapi.testclient import TestClient  # noqa: PLC0415
    from app.main import app  # noqa: PLC0415

    return TestClient, app


@pytest.fixture(scope="session")
def base_url() -> str:
    return _backend_base_url()


@pytest.fixture(scope="session")
def frontend_url() -> str:
    return _frontend_base_url()


@pytest.fixture(scope="session")
def _testclient_session_bundle() -> Generator[tuple[Any, Any] | None, None, None]:
    if not _use_testclient():
        yield None
        return

    tmp_dir = Path(tempfile.mkdtemp(prefix="e2e_tc_"))
    db_path = tmp_dir / "e2e_session.db"
    prev_db_url = os.environ.get("DATABASE_URL")
    try:
        TestClient, app = _load_testclient_app(db_path)
        yield TestClient, app
    finally:
        db_mod = sys.modules.get("app.core.database")
        if db_mod is not None and hasattr(db_mod, "engine"):
            db_mod.engine.dispose()
        if prev_db_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db_url
        shutil.rmtree(tmp_dir, ignore_errors=True)


@pytest.fixture(scope="session")
def api_client(_testclient_session_bundle) -> Generator[httpx.Client, None, None]:
    """Authenticated HTTP client targeting live backend or E2E_USE_TESTCLIENT=1."""
    headers = {"Authorization": f"Bearer {_auth_token()}"}

    if _testclient_session_bundle is not None:
        TestClient, app = _testclient_session_bundle
        with TestClient(app, headers=headers) as client:
            resp = client.get("/health")
            assert resp.status_code == 200 and resp.json().get("status") == "ok", (
                f"TestClient /health preflight failed: {resp.status_code} {resp.text}"
            )
            yield client
        return

    url = _backend_base_url()
    with httpx.Client(base_url=url, headers=headers, timeout=20.0) as client:
        try:
            resp = client.get("/health")
        except httpx.HTTPError as exc:
            pytest.fail(
                f"Backend unreachable at {url}/health ({exc}). "
                f"Start backend or set E2E_USE_TESTCLIENT=1."
            )
        if resp.status_code != 200 or resp.json().get("status") != "ok":
            pytest.fail(
                f"Backend /health preflight failed at {url}/health: "
                f"{resp.status_code} {resp.text}"
            )
        yield client


@pytest.fixture(scope="session")
def unauth_client(
    _testclient_session_bundle,
    request: pytest.FixtureRequest,
) -> Generator[httpx.Client, None, None]:
    """Unauthenticated HTTP client targeting the same backend without Authorization header."""
    if _testclient_session_bundle is not None:
        session_client = request.getfixturevalue("api_client")
        # Share the session TestClient's ASGI transport so app lifespan is not entered twice
        with httpx.Client(
            transport=session_client._transport,  # type: ignore[arg-type]
            base_url=str(session_client.base_url),
            timeout=20.0,
        ) as client:
            yield client
        return

    url = _backend_base_url()
    with httpx.Client(base_url=url, timeout=20.0) as client:
        yield client


@pytest.fixture(scope="function")
def isolated_api_client(request: pytest.FixtureRequest) -> Generator[httpx.Client, None, None]:
    """Clean-DB backend client for cumulative-state tests (24h cap, >3sigma, probation)."""
    headers = {"Authorization": f"Bearer {_auth_token()}"}
    backend_main = BACKEND_DIR / "app" / "main.py"

    # Prefer isolated uvicorn subprocess whenever local backend exists (even under E2E_USE_TESTCLIENT=1)
    # so process-global sys.modules and session api_client's engine are never mutated.
    if _remote_only() or not backend_main.exists():
        if _use_testclient():
            bundle = request.getfixturevalue("_testclient_session_bundle")
            assert bundle is not None
            TestClient, app = bundle
            from sqlalchemy import create_engine  # noqa: PLC0415
            from sqlalchemy.orm import sessionmaker  # noqa: PLC0415
            from app.core.database import get_db, init_db  # noqa: PLC0415

            tmp_dir = Path(tempfile.mkdtemp(prefix="e2e_iso_tc_"))
            db_path = tmp_dir / "e2e_iso.db"
            iso_engine = create_engine(
                f"sqlite:///{db_path.as_posix()}",
                connect_args={"check_same_thread": False},
            )
            IsoSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=iso_engine)
            init_db(target_engine=iso_engine, session_factory=IsoSessionLocal)

            def _override_get_db():
                db = IsoSessionLocal()
                try:
                    yield db
                finally:
                    db.close()

            prev_override = app.dependency_overrides.get(get_db)
            app.dependency_overrides[get_db] = _override_get_db
            try:
                with TestClient(app, headers=headers) as client:
                    resp = client.get("/health")
                    assert resp.status_code == 200
                    yield client
            finally:
                if prev_override is None:
                    app.dependency_overrides.pop(get_db, None)
                else:
                    app.dependency_overrides[get_db] = prev_override
                iso_engine.dispose()
                shutil.rmtree(tmp_dir, ignore_errors=True)
            return

        url = _backend_base_url()
        with httpx.Client(base_url=url, headers=headers, timeout=20.0) as client:
            yield client
        return

    tmp_dir = Path(tempfile.mkdtemp(prefix="e2e_iso_"))
    db_path = tmp_dir / "e2e_isolated.db"
    port = _find_free_port()
    iso_url = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"

    venv_site = BACKEND_DIR / ".venv" / "Lib" / "site-packages"
    py_paths = [str(BACKEND_DIR)]
    if venv_site.exists():
        py_paths.append(str(venv_site))
    if env.get("PYTHONPATH"):
        py_paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(py_paths)

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    try:
        deadline = time.monotonic() + 20.0
        ready = False
        with httpx.Client(base_url=iso_url, headers=headers, timeout=20.0) as client:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    out, err = proc.communicate(timeout=2)
                    pytest.fail(
                        f"Isolated uvicorn exited early ({proc.returncode}): "
                        f"{err.decode('utf-8', errors='replace') or out.decode('utf-8', errors='replace')}"
                    )
                try:
                    resp = client.get("/health")
                    if resp.status_code == 200 and resp.json().get("status") == "ok":
                        ready = True
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.15)

            if not ready:
                pytest.fail(f"Isolated uvicorn failed to become ready at {iso_url}/health within 20s")
            yield client
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        shutil.rmtree(tmp_dir, ignore_errors=True)


@pytest.fixture(scope="session")
def frontend_client() -> Generator[httpx.Client, None, None]:
    """HTTP client targeting live Vite frontend, skipping cleanly only if E2E_SKIP_FRONTEND=1."""
    if _skip_frontend():
        pytest.skip("Frontend checks skipped (E2E_SKIP_FRONTEND=1)")

    url = _frontend_base_url()
    with httpx.Client(base_url=url, timeout=15.0, follow_redirects=True) as client:
        try:
            resp = client.get("/")
        except httpx.HTTPError as exc:
            pytest.fail(
                f"Frontend unreachable at {url}/ ({exc}). "
                f"Start frontend dev/preview server or set E2E_SKIP_FRONTEND=1."
            )
        if resp.status_code != 200 or "<html" not in resp.text.lower():
            pytest.fail(
                f"Frontend preflight failed at {url}/: status={resp.status_code}"
            )
        yield client


@pytest.fixture(scope="function")
def browser_page(frontend_client: httpx.Client, frontend_url: str):
    """Playwright page fixture guarded by pytest.importorskip and Edge/Chrome fallback."""
    if _skip_frontend():
        pytest.skip("Frontend browser tests skipped (E2E_SKIP_FRONTEND=1)")

    sync_api = pytest.importorskip(
        "playwright.sync_api",
        reason="playwright is not installed in the active Python environment",
    )

    page_errors: list[str] = []
    with sync_api.sync_playwright() as pw:
        browser = None
        last_exc: Exception | None = None
        for channel in ("msedge", "chrome", None):
            try:
                kwargs: dict[str, Any] = {"headless": True}
                if channel is not None:
                    kwargs["channel"] = channel
                browser = pw.chromium.launch(**kwargs)
                break
            except Exception as exc:  # pragma: no cover - environment dependent
                last_exc = exc
        if browser is None:
            pytest.skip(f"No Chromium/Edge/Chrome browser binary usable by Playwright: {last_exc}")

        context = browser.new_context(accept_downloads=True)
        page = context.new_page()
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page._e2e_page_errors = page_errors  # type: ignore[attr-defined]
        page._e2e_frontend_url = frontend_url  # type: ignore[attr-defined]
        try:
            yield page
        finally:
            context.close()
            browser.close()


@pytest.fixture(scope="function")
def seeded_account_id(api_client: httpx.Client) -> str:
    return get_first_account_id(api_client)


@pytest.fixture(scope="function")
def restore_preferences(api_client: httpx.Client) -> Generator[dict[str, Any], None, None]:
    """Snapshot current user preferences and restore them after the test."""
    resp = api_client.get("/api/v1/preferences")
    assert resp.status_code == 200, f"GET /preferences failed: {resp.status_code} {resp.text}"
    original = resp.json()
    restore_payload = {
        key: original[key]
        for key in (
            "per_transaction_cap",
            "daily_cap",
            "monthly_cap",
            "notify_email",
            "notify_push",
        )
        if key in original
    }
    try:
        yield original
    finally:
        if restore_payload:
            api_client.put("/api/v1/preferences", json=restore_payload)
