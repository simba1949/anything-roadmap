"""Trusted maintenance host. Deploy separately with an isolated, approved inference worker.

The worker receives a blind request on stdin and emits only model text on stdout.
Pin the worker and model at deployment. Never put signing credentials in a project.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid


def main():
    request = json.loads(sys.stdin.buffer.read().decode("utf8"))
    binding = request["binding"]
    worker = Path(os.environ["ROADMAP_ISOLATED_WORKER"])
    if not worker.is_absolute() or not worker.is_file():
        raise ValueError("isolated worker unavailable")
    if (binding["model"] != os.environ["ROADMAP_HOST_MODEL"]
            or binding["config"] != os.environ["ROADMAP_HOST_CONFIG"]
            or hashlib.sha256(worker.read_bytes()).hexdigest() != os.environ["ROADMAP_WORKER_SHA256"]):
        raise ValueError("worker identity mismatch")
    # The launcher must enforce OS isolation. Do not forward host credentials.
    env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP", "PATH") if k in os.environ}
    prompt = dict(samples=request["samples"], dimensions=request["dimensions"],
                  instruction=request["instruction"], model=binding["model"], config=binding["config"])
    worker_cmd = [sys.executable, "-I", str(worker)] if worker.suffix.lower() == ".py" else [str(worker)]
    start = time.time()
    run = subprocess.run(worker_cmd, env=env, input=json.dumps(prompt, ensure_ascii=False).encode(),
                         stdout=subprocess.PIPE, timeout=840)
    end = time.time()
    if run.returncode:
        sys.stderr.buffer.write(run.stdout)
        return run.returncode
    transcript = run.stdout.decode("utf8")
    try:
        rows = json.loads(transcript)
        if not isinstance(rows, dict) or rows.keys() != prompt["samples"].keys():
            raise ValueError("incomplete worker output")
        payload = json.dumps(dict(binding=binding, execution="PRODUCTION", run_id=uuid.uuid4().hex,
                                  started=start, ended=end, transcript=transcript),
                             ensure_ascii=False, allow_nan=False).encode()
        signature = subprocess.run(["openssl", "dgst", "-sha256", "-sign",
                                    os.environ["ROADMAP_HOST_SIGNING_KEY"]],
                                   input=payload, stdout=subprocess.PIPE, check=True, timeout=15).stdout
    except Exception:
        sys.stderr.buffer.write(run.stdout)
        raise
    print(json.dumps(dict(payload=base64.b64encode(payload).decode(),
                          signature=base64.b64encode(signature).decode())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
