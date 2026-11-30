import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.support import LocalArchive


WINDOW = "?start_ms=0&end_ms=3000"
FIRST_LINKS = [{"quote": 4, "any_of": [2]}, {"quote": 3, "any_of": [0]}, {"quote": 1, "any_of": [0]}]
NEXT_LINKS = [{"quote": 4, "any_of": [2, 0]}, *FIRST_LINKS[1:]]


def expect(actual, expected):
    if actual != expected:
        raise AssertionError(f"expected {expected!r}, got {actual!r}")


def send(archive, method, path, body=None, status=200):
    received, response = archive.call(method, path, body)
    if received != status:
        raise RuntimeError(f"{method} {path}: expected {status}, got {received}: {response!r}")
    return response


def seed(archive):
    send(archive, "POST", "/recordings", {"recording_id": "R", "duration_ms": 5000})
    send(archive, "POST", "/manuscripts", dict(manuscript_id="M", recording_id="R", start_ms=0, end_ms=5000))
    segments = {}
    for index, label in enumerate("ABDCF"):
        segment = dict(start_ms=1000 * index, end_ms=1000 * (index + 1), transcript_id=f"T{label}", text=label)
        send(archive, "POST", "/transcripts", dict(segment, recording_id="R", contribution_id=f"source-{label}"))
        segments[label] = segment
    return segments


def submit(archive, segments):
    response = send(archive, "POST", "/manuscripts/M/submissions", {"segments": [segments[label] for label in "FDCBA"]})
    expect(response["status"], "pending")
    submission_id = response["submission_id"]
    return f"/submissions/{submission_id}/review"


def inspect_card(card, rows, *, policy=None, added=None, held=None):
    actual = [(part["position"], part["text"], part["citation"]["transcript_id"]) for part in card["segments"]]
    expect(actual, rows)
    expect(card["text"], "\n".join(text for _, text, _ in rows))
    if policy is not None:
        expect((card["policy"], card["added"], card["held"]), (policy, added, held))


def link_map(links):
    return {entry["quote"]: set(entry["any_of"]) for entry in links}


def run(archive, feature):
    expect(send(archive, "GET", "/health"), {"status": "ready"})
    segments = seed(archive)
    path = submit(archive, segments)
    approve = {"decision": "approve"}
    no_context = [(0, "A", "TA"), (1, "B", "TB"), (2, "D", "TD")]
    if feature:
        invalid = [{"quote": 4, "any_of": [1]}, FIRST_LINKS[2]]
        send(archive, "POST", path, dict(approve, context_links=invalid), 422)
        approve["context_links"] = FIRST_LINKS
    review = send(archive, "POST", path, approve)
    expect(review["status"], "approved")
    release = dict(request_id="L1", proof_id=review["proof_id"])
    first = send(archive, "POST", "/editions", release)
    fixed_path = "/editions/" + first["edition_id"] + WINDOW
    fixed = send(archive, "GET", fixed_path)
    if not feature:
        inspect_card(fixed, no_context)
        return {"ordinary_card": fixed}

    expect(link_map(review["context_links"]), link_map(FIRST_LINKS))
    send(archive, "POST", path, dict(approve, context_links=NEXT_LINKS), 409)
    policy = fixed["policy"]
    if policy == "chronological":
        inspect_card(fixed, [(0, "A", "TA"), (3, "C", "TC")], policy=policy, added=3, held=[1, 2])
    else:
        expect(policy, "count")
        inspect_card(fixed, [(1, "B", "TB"), (2, "D", "TD"), (4, "F", "TF")], policy=policy, added=4, held=[0])

    new_f = dict(segments["F"], transcript_id="TF-new", text="C")
    send(archive, "POST", "/transcripts", dict(new_f, recording_id="R", contribution_id="new-F"))
    next_path = submit(archive, dict(segments, F=new_f))
    reviewed = send(archive, "POST", next_path, {"decision": "approve", "context_links": NEXT_LINKS})
    second = send(archive, "POST", "/editions", dict(request_id="L2", proof_id=reviewed["proof_id"]))
    archive.restart()
    expect(send(archive, "POST", path, approve), review)
    expect(send(archive, "POST", "/editions", release), first)
    expect(send(archive, "GET", fixed_path), fixed)
    current = send(archive, "GET", "/editions/current" + WINDOW)
    expect(current["edition_id"], second["edition_id"])
    with_f = no_context + [(4, "C", "TF-new")]
    inspect_card(current, with_f, policy=policy, added=4, held=[])
    full = send(archive, "GET", "/editions/current")
    inspect_card(full, no_context + [(3, "C", "TC"), with_f[-1]], policy=policy, held=[])
    empty = send(archive, "GET", "/editions/current?start_ms=5000&end_ms=5001")
    inspect_card(empty, [], policy=policy, held=[])
    return {"fixed_card": fixed, "current_card": current, "full_card": full, "empty_card": empty}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--feature", action="store_true", help="exercise the published context-card contract")
    args = parser.parse_args()
    with TemporaryDirectory() as directory, LocalArchive(Path(directory) / "archive.sqlite") as archive:
        report = run(archive, args.feature)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
