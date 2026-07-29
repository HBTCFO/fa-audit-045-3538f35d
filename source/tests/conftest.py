from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
from pathlib import Path

import pytest

from foodagent_local_backend.config import BackendConfig
from foodagent_local_backend.errors import SafeBackendError
from foodagent_local_backend.models import JobStage
from foodagent_local_backend.pipeline import BrowserReadiness


FIXTURE_PATH = (
    Path(__file__).parent
    / "fixtures"
    / "first-pwa-basket-plan-v1.1.json"
)


@pytest.fixture
def plan_fixture() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def config(tmp_path: Path) -> BackendConfig:
    pwa_dist = tmp_path / "dist"
    pwa_dist.mkdir()
    (pwa_dist / "index.html").write_text("ok", encoding="utf-8")
    return BackendConfig(
        data_dir=tmp_path / "data",
        pwa_dist=pwa_dist,
        cdp_endpoint="http://127.0.0.1:9223",
    ).validate()


class FakeRunner:
    def __init__(
        self,
        fixture: dict,
        *,
        error_code: str | None = None,
        needs_user_action: bool = False,
        block: bool = False,
    ) -> None:
        self.fixture = fixture
        self.error_code = error_code
        self.needs_user_action = needs_user_action
        self.block = block
        self.started = threading.Event()
        self.release = threading.Event()
        self.run_count = 0

    def inspect_browser(self) -> BrowserReadiness:
        return BrowserReadiness(True, True)

    def run(
        self,
        lines,
        *,
        progress,
        cancel_event,
        clarification_callback=None,
    ):
        del clarification_callback
        self.run_count += 1
        self.started.set()
        if self.block:
            while not self.release.wait(0.01):
                if cancel_event.is_set():
                    from foodagent_local_backend.errors import PipelineCancelled

                    raise PipelineCancelled()
        if self.error_code:
            raise SafeBackendError(
                self.error_code,
                needs_user_action=self.needs_user_action,
            )
        for index, _line in enumerate(lines):
            progress(JobStage.FETCHING_CATALOG, index)
            progress(JobStage.MATCHING_PRODUCTS, index + 1)
        progress(JobStage.BUILDING_RECOMMENDATIONS, len(lines))
        progress(JobStage.EXPORTING_PLAN, len(lines))
        plan = copy.deepcopy(self.fixture)
        templates = plan["items"]
        items = []
        subtotal = 0.0
        total_packages = 0
        for index, line in enumerate(lines):
            item = copy.deepcopy(templates[index % len(templates)])
            item["lineId"] = line.line_id
            item["originalText"] = line.text
            item["requestedPackages"] = line.requested_packages
            item["lineTotalRub"] = round(
                float(item["packagePriceRub"]) * line.requested_packages,
                2,
            )
            items.append(item)
            subtotal += item["lineTotalRub"]
            total_packages += line.requested_packages
        plan["items"] = items
        plan["unresolvedLines"] = []
        plan["consentRequiredLines"] = []
        plan["summary"].update(
            {
                "selectedLineCount": len(items),
                "unresolvedLineCount": 0,
                "consentRequiredLineCount": 0,
                "totalPackages": total_packages,
                "productSubtotalRub": round(subtotal, 2),
            }
        )
        digest_source = json.dumps(
            {
                "lines": [
                    line.model_dump(by_alias=True) for line in lines
                ],
                "items": items,
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
        plan["planId"] = "plan-" + hashlib.sha256(digest_source).hexdigest()[:24]
        return plan


def wait_for_terminal(client, job_id: str, timeout: float = 3.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/plan-jobs/{job_id}")
        assert response.status_code == 200
        payload = response.json()
        if payload["status"] in {
            "needs_user_action",
            "succeeded",
            "failed",
            "cancelled",
        }:
            return payload
        time.sleep(0.01)
    raise AssertionError("job did not reach a terminal state")
