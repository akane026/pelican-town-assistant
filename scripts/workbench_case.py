"""Run one frozen player case through a clean candidate workbench over HTTP."""
import argparse
from contextlib import contextmanager
from filelock import FileLock, Timeout
import base64
import hashlib
import json
import secrets
import sys
import threading
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def setup(install, project):
    if install == project or not (install / "data/latest_candidate.json").is_file():
        raise ValueError("Import a candidate into an isolated install first")
    config = dotenv_values(project / ".env")
    settings = install / ".env"
    if settings.exists() and set(dotenv_values(settings)) - {"CHATECNU_MAX_CALLS"}:
        raise ValueError("The target installation must have no private settings")
    settings.write_text("CHATECNU_MAX_CALLS=" + config["CHATECNU_MAX_CALLS"] + "\n")
    logs = install / "artifacts/v3/model/logs"
    logs.parent.mkdir(parents=True, exist_ok=True)
    shared = project / "artifacts/v3/model/logs"
    try:
        logs.symlink_to(shared, target_is_directory=True)
    except FileExistsError:
        pass
    if logs.resolve() != shared.resolve():
        raise ValueError("Use the shared real provider call ledger")
    return config["CHATECNU_API_KEY"]


def request_case(client, case, manifest, report, key, install, confirm, vision_only=False):
    def request(method, route, **kwargs):
        response = client.request(method, route, **kwargs)
        report["routes"][method + " " + route] = response.status_code
        response.raise_for_status()
        return response.json()

    def post(route, body, **kwargs):
        return request("POST", route, json=body, **kwargs)

    auth = request("GET", "/api/auth")
    client.headers.update({"Origin": str(client.base_url).rstrip("/"), "X-CSRF-Token": auth["csrf"]})
    post("/api/auth/register", {"username": "eval_" + secrets.token_hex(6),
                                "password": secrets.token_urlsafe(24)})
    task = post("/api/task", {"mode": "candidate_diagnostic"})
    tid = task["task_id"]
    report.update(snapshot=task["snapshot_id"], task_id=tid)
    if "image" in case:
        spec = case["image"]
        image = (manifest.parent / spec["path"]).resolve()
        if sha(image) != spec["sha256"]:
            raise ValueError("The screenshot hash differs from the frozen protocol")
        payload = base64.b64encode(image.read_bytes()).decode("ascii")
        upload = post("/api/upload", {"task_id": tid, "data": payload})
        match = post("/api/region", {"task_id": tid, "revision": task["revision"],
                                     "image_id": upload["image_id"], "bbox": spec["bbox"],
                                     "kind": spec["kind"]})
        report.update(image_sha256=spec["sha256"], bbox=spec["bbox"], kind=spec["kind"],
                      match=match["match"], region_id=match["region"]["region_id"])
    if vision_only:
        expected = case["expected"]["entity_id"]
        ids = [r["entity_id"] for r in report["match"]["candidates"]]
        report.update(mode="http_region_without_model", expected_entity=expected, returned_ids=ids,
                      passed=ids == ([expected] if expected else []))
        return
    def turn(message):
        post("/api/chat", {"task_id": tid, "message": message},
             headers={"Authorization": "Bearer " + key})
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            detail = request("GET", "/api/task", params={"id": tid, "task_id": tid})
            if not detail["running"]:
                return detail
            time.sleep(2)
        raise TimeoutError("No terminal task state in 600 seconds")

    detail = turn(case["question"])
    state = detail["task"]
    def inspect_ref(ref):
        drawer = request("GET", "/api/record", params={"id": ref, "task_id": tid})
        assert drawer["snapshot_id"] == task["snapshot_id"] and drawer["record"]["id"] == ref
        sources = []
        for ev in drawer["evidence"]:
            raw = (install / ev["raw_path"]).resolve()
            if not raw.is_relative_to(install) or sha(raw) != ev["source_sha256"]:
                raise ValueError("A citation's frozen source differs")
            if hashlib.sha256(ev["quote"].encode()).hexdigest() != ev["quote_sha256"]:
                raise ValueError("A citation's displayed quote differs")
            sources.append({k: ev[k] for k in ("id", "page_id", "url", "locator", "quote", "source_sha256")})
        return {"sources": sources, "quarantined": drawer.get("quarantined", False)}

    report.update(answer=state["answer"], inputs=state["inputs"], events=detail["events"],
                  citation_drawers={ref:inspect_ref(ref) for ref in state["answer"].get("claim_evidence_refs", [])})
    if case.get("turns"):
        if confirm:
            raise ValueError("Scripted followups cannot supply simulated image confirmation")
        report["followups"] = []
        for message in case["turns"]:
            if not isinstance(message, str) or not message.strip():
                raise ValueError("Expected a non-empty followup")
            previous = len(detail["events"])
            detail = turn(message)
            state = detail["task"]
            answer = state["answer"]
            report["followups"].append({
                "question": message, "answer": answer, "inputs": state["inputs"],
                "events": detail["events"][previous:],
                "citation_drawers": {ref: inspect_ref(ref) for ref in answer.get("claim_evidence_refs", [])},
            })
    if confirm and len(report.get("match", {}).get("candidates", [])) == 1:
        chosen = report["match"]["candidates"][0]["entity_id"]
        if "entity_id" in case.get("expected", {}) and case["expected"]["entity_id"] != chosen:
            report["confirmation_skipped"] = "CANDIDATE_DIFFERS_FROM_FROZEN_LABEL"
            return
        updated = post("/api/confirm", {"task_id": tid, "revision": state["revision"],
                                       "region_id": match["region"]["region_id"], "entity_id": chosen})
        followup = turn(case.get("followup", "我刚才已经手动确认了。请告诉我确认的是哪一种物品，不用判断数量和品质。"))
        report["simulated_confirmation"] = {"selected_id": chosen, "inputs_after_confirm": updated["inputs"],
                                            "citation_drawers":{ref:inspect_ref(ref) for ref in followup["task"]["answer"].get("claim_evidence_refs", [])},
                                            "answer": followup["task"]["answer"], "events": followup["events"][len(detail["events"]):]}


@contextmanager
def provider_slot(directory):
    """Opt-in concurrency limit shared by isolated HTTP evaluation processes."""
    limit = directory / ".parallelism"
    if not limit.is_file():
        yield
        return
    while True:
        count = int(limit.read_text().strip())
        if count < 1:
            raise ValueError("Expected a positive parallelism limit")
        for index in range(count):
            slot = FileLock(directory / f".worker-{index}.lock")
            try:
                slot.acquire(timeout=0)
            except Timeout:
                continue
            try:
                yield
            finally:
                slot.release()
            return
        time.sleep(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("install", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--exercise-confirmation", action="store_true", help="Select the unique candidate as a simulated test user")
    parser.add_argument("--vision-only", action="store_true", help="Evaluate the uploaded region over HTTP without requesting a model answer")
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[1]
    install = args.install.resolve()
    if install == project or not (install/"data/latest_candidate.json").is_file():
        parser.error("The target must be an isolated installation with a candidate")
    spec = read(args.manifest)
    if args.vision_only and ("image" not in spec or args.exercise_confirmation):
        parser.error("--vision-only requires an image case and excludes simulated confirmation")
    key = None if args.vision_only else setup(install, project)
    sys.path.insert(0, str(install))
    from stardew_agent.core import ROOT
    from stardew_agent.server import make_server
    if ROOT != install:
        raise ValueError("Run against the isolated install")
    report = {"case": spec["id"], "question": spec["question"], "source": spec["source"],
              "manifest_sha256": sha(args.manifest), "human_confirmation_supplied": False,
              "code": {p.name: sha(p) for p in sorted((install / "stardew_agent").glob("*.py"))},
              "routes": {}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with provider_slot(args.output.parent), args.output.open("x", encoding="utf-8") as output:
        try:
            with make_server(port=0) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}",
                                      timeout=120, trust_env=False) as client:
                        request_case(client, spec, args.manifest, report, key, install, args.exercise_confirmation, args.vision_only)
                finally:
                    server.shutdown()
                    thread.join(5)
        except Exception as exc:
            report["error"] = type(exc).__name__
            raise
        finally:
            json.dump(report, output, indent=2, ensure_ascii=False)
    print(spec["id"], report.get("passed", (report.get("answer") or {}).get("status")), args.output)


if __name__ == "__main__":
    main()
