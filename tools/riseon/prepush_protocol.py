"""A prepush session has ordered events and exactly one terminal result."""
import json

VERSION = 1


class Writer:
    def __init__(self, stream, request):
        self.stream, self.request, self.sequence = stream, request, 0

    def emit(self, event, **values):
        record = dict(version=VERSION, request=self.request, sequence=self.sequence, event=event, **values)
        self.stream.write(json.dumps(record, ensure_ascii=True) + "\n")
        self.stream.flush()
        self.sequence += 1


def records(data, request):
    """Validate the entire stream; a valid JSON suffix cannot hide a broken run."""
    result = []
    for line in data.decode("utf-8").splitlines():
        row = json.loads(line)
        if (not isinstance(row, dict) or row.get("version") != VERSION or row.get("request") != request or
                row.get("sequence") != len(result) or row.get("event") not in ("phase", "result") or
                (result and result[-1]["event"] == "result")):
            raise ValueError("Invalid prepush session event")
        result.append(row)
    return result


def report(data, request, payload_sha256):
    events = records(data, request)
    if (not events or events[0].get("phase") != "bootstrap" or events[-1]["event"] != "result" or
            events[-1].get("payloadSha256") != payload_sha256 or not isinstance(events[-1].get("report"), dict)):
        raise ValueError("Incomplete prepush session")
    return events[-1]["report"], events
