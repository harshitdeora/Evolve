"""Require a passing automatic analysis for the exact pushed main revision."""

import json
import os
import time
from urllib.parse import urlencode
from urllib.request import urlopen


def fetch(endpoint, **params):
    url = "https://sonarcloud.io/api/" + endpoint + "?" + urlencode(params)
    with urlopen(url, timeout=15) as response:
        return json.load(response)


def require_gate(revision, read=fetch, wait=time.sleep):
    for attempt in range(30):
        result = read("project_analyses/search", project="harshitdeora_Evolve", branch="main", ps=25)
        analysis = next((a for a in result["analyses"] if a.get("revision") == revision), None)
        if analysis:
            gate = read("qualitygates/project_status", analysisId=analysis["key"])["projectStatus"]
            print("SonarQube Cloud", revision, analysis["key"], gate["status"])
            if gate["status"] != "OK":
                raise RuntimeError("Main quality gate did not pass")
            return
        if attempt < 29:
            wait(10)
    raise TimeoutError("No automatic SonarQube Cloud analysis found for this revision")


if __name__ == "__main__":
    require_gate(os.environ["GITHUB_SHA"])
