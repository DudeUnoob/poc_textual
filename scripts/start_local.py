"""Start the localhost preview and its one census worker against the same database."""
import asyncio
import os
from pathlib import Path
import sys

import uvicorn

ROOT = Path(__file__).resolve().parents[1]


async def serve(port=8000):
    config = uvicorn.Config("workbench.web:app", host="127.0.0.1", port=port, access_log=False)
    server = uvicorn.Server(config)
    # Bind first. A duplicate launcher must not reclaim a live worker's run.
    with config.bind_socket() as sock:
        web = asyncio.create_task(server.serve(sockets=[sock]))
        worker = None
        try:
            while not server.started:
                if web.done():
                    await web
                    raise RuntimeError("Local web startup failed")
                await asyncio.sleep(.1)
            worker = await asyncio.create_subprocess_exec(
                sys.executable, "-u", "-m", "workbench.worker", cwd=ROOT)
            while not web.done():
                if worker and worker.returncode is not None and not server.should_exit:
                    # Leave the web UI and review data available for diagnosis.
                    # A second launcher can also be using the existing worker.
                    print("The launched worker exited. Check queue health in the workbench.", flush=True)
                    worker = None
                await asyncio.sleep(.5)
            await web
        finally:
            server.should_exit = True
            if worker and worker.returncode is None:
                worker.terminate()
                await worker.wait()
            await web


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    data = ROOT / "outputs/row-preview/workbench"
    os.environ.update(PYTHONPATH=str(ROOT / "src"), WORKBENCH_DATA_DIR=str(data),
                      WORKBENCH_DATABASE_URL="sqlite:///" + (data / "workbench.db").as_posix(),
                      WORKBENCH_COOKIE_SECURE="0")
    audit = ROOT / "results/expanded-1880-1910/audit/audit.json"
    if audit.is_file():
        os.environ["WORKBENCH_POLICY_AUDIT"] = str(audit)
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
