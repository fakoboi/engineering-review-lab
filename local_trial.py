"""Opt-in Claude Code smoke test with a loopback llama.cpp server and synthetic data."""
import argparse
import json
from pathlib import Path
import socket
import subprocess
import time
from urllib.request import urlopen
from uuid import uuid4

import platforms_cli as cli
from claims import file_hash

MODEL_SHA256 = "9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031"


def grammar(packet):
    # Fix transport identifiers and JSON syntax only. No labels or answers are supplied.
    parts = [json.dumps("[")]
    for n, task in enumerate(packet["tasks"]):
        prefix = ("," if n else "") + json.dumps(
            dict(slot=packet["slot"], UT=task["UT"], revision=task["revision"]))[:-1]
        parts += [json.dumps(prefix + ', "decision": "'), 'label',
                  json.dumps('", "criterion": "'), 'note', json.dumps('", "reason": "'),
                  'note', json.dumps('"}')]
    parts.append(json.dumps("]"))
    return ("root ::= " + " ".join(parts) + '\nlabel ::= "include" | "exclude" | "unclear"\n'
            + r'note ::= [^"\\\r\n\t]{2,100}' + "\n")


def local(host, text, folder, executable, model):
    packet = json.loads(text.split("without Markdown.\n")[-1])
    schema = folder / "response.gbnf"
    schema.write_text(grammar(packet), encoding="utf8")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    args = [str(executable), "-m", str(model), "--alias", "qwen3-local", "--host", "127.0.0.1",
            "--port", str(port), "-c", "8192", "-np", "1", "--no-webui", "--offline",
            "--reasoning", "off", "--grammar-file", str(schema), "--temp", "0"]
    with (folder / "server.log").open("w", encoding="utf8") as log:
        proc = subprocess.Popen(args, cwd=folder, stdout=log, stderr=log,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            for _ in range(120):
                if proc.poll() is not None:
                    raise RuntimeError((folder / "server.log").read_text(encoding="utf8", errors="replace"))
                try:
                    with urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as status:
                        if status.status == 200:
                            break
                except OSError:
                    time.sleep(0.25)
            else:
                raise TimeoutError("Local model not ready")
            rows, info = cli.invoke_synthetic(host, text, folder, local_port=port)
            info.update(model=model.name, model_sha256=MODEL_SHA256, server_sha256=file_hash(executable),
                        constrained_json=True)
            return rows, info
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=15)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("server", type=Path)
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    if file_hash(args.model) != MODEL_SHA256:
        raise ValueError("Expected Qwen/Qwen3-0.6B-GGUF Q8_0")
    def invoke(host, text, folder):
        if host == "claude":
            return local(host, text, folder, args.server.resolve(), args.model.resolve())
        return cli.invoke_synthetic(host, text, folder)
    data = cli.synthetic(cli.ROOT / ".checks", invoke)
    target = cli.ROOT / ".checks" / ("local-" + uuid4().hex + ".json")
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(target)


if __name__ == "__main__":
    main()
