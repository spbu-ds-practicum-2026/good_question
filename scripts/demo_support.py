"""Console evidence for the integration-test scenarios."""

import json


class Presenter:
    def text(self, message):
        print(message, flush=True)

    def evidence(self, message, **values):
        self.text(f"{message}\n{json.dumps(values, ensure_ascii=False, default=str, indent=2)}")

    def check(self, message, actual, expected):
        self.evidence(message, actual=actual, expected=expected)
        assert actual == expected, message

    def finish(self, message):
        self.text(f"OK — {message}")


def get_presenter():
    return Presenter()
