"""`core.skill.feedback`: someone says a reply was wrong, and the administrator hears of it.

The core holds the last request of each satellite or chat, and keeps the reports; this asks what
should have happened, and may tell a device in Home Assistant that there is a report.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field

from seneschal.api import (
    MODULE_API_VERSION,
    Ask,
    FactSpec,
    HaAccess,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    OutcomeSpec,
    RequestContext,
    TextFact,
    ToolSpec,
)

TOOL = "core.feedback.report"
#: What the notification says. Not in the character's words: it is for the administrator, and it
#: holds nothing that was said, since it may pass through the phone maker's servers.
NOTICE = "There is new feedback about a reply from {character}. Open Seneschal's panel to read it."


class FeedbackSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    notify: str = Field(
        default="",
        pattern=r"^(notify\.[a-z0-9_]+)?$",
        max_length=255,
        title="Tell",
        description="The device Home Assistant notifies of new feedback; empty: none.",
    )


class FeedbackSkill(Module[FeedbackSettings]):
    settings_model = FeedbackSettings

    def __init__(self, host: ModuleHost, settings: FeedbackSettings) -> None:
        super().__init__(host, settings)
        self._problem = ""
        self._tasks: set[asyncio.Task[None]] = set()

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="core.skill.feedback",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            tools=(
                ToolSpec(
                    id=TOOL,
                    arguments={"expected": "string?"},
                    description="Tell the administrator that the last reply was wrong",
                    verbatim=("expected",),
                    outcomes=(
                        "core.feedback.ask",
                        "core.feedback.sent",
                        "core.feedback.cancelled",
                        "core.feedback.error.nothing",
                        "core.feedback.error.not_kept",
                    ),
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="core.feedback.ask",
                    description="Asks what should have happened, saying what was heard",
                    facts={
                        "heard": FactSpec(
                            type="text",
                            example=TextFact(value="turn on the lamp"),
                            description="The request, as speech-to-text heard it",
                        )
                    },
                ),
                OutcomeSpec(
                    key="core.feedback.sent", description="The administrator has the report"
                ),
                OutcomeSpec(
                    key="core.feedback.cancelled", description="“Never mind”: nothing was reported"
                ),
                OutcomeSpec(
                    key="core.feedback.error.nothing",
                    description="Nothing was asked here in the last five minutes",
                ),
                OutcomeSpec(
                    key="core.feedback.error.not_kept",
                    description="The report could not be kept: secrets are locked, or the "
                    "database cannot be written",
                ),
            ),
            ha=HaAccess(domains=("notify",), actions=("notify.send_message",)),
        )

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()

    def health(self) -> Health:
        if not self.host.feedback.ready:
            return Health.down("feedback cannot be kept: secrets or the database are locked")
        return Health.degraded(self._problem) if self._problem else Health.ok()

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        if tool_id != TOOL:
            raise ValueError(f"unknown tool {tool_id}")
        box = self.host.feedback
        heard = box.last(context)
        if heard is None:
            return Outcome(key="core.feedback.error.nothing", severity="warning")
        if not box.ready:
            return Outcome(key="core.feedback.error.not_kept", severity="error")
        expected = str(arguments.get("expected") or "").strip()
        if not expected:
            return Outcome(
                key="core.feedback.ask",
                facts={"heard": TextFact(value=heard)},
                ask=Ask(argument="expected", words=True, cancelled="core.feedback.cancelled"),
            )
        if not await box.send(context, expected):
            return Outcome(key="core.feedback.error.not_kept", severity="error")
        if self.settings.notify:
            # The reply does not wait for a phone.
            task = asyncio.create_task(self._notify(context.character_name or "a character"))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return Outcome(key="core.feedback.sent")

    async def _notify(self, character: str) -> None:
        try:
            await self.host.home_assistant.command(
                "call_service",
                domain="notify",
                service="send_message",
                target={"entity_id": self.settings.notify},
                service_data={"message": NOTICE.format(character=character)},
            )
        except (HomeAssistantError, HomeAssistantUnavailable, TimeoutError) as err:
            self._problem = f"{self.settings.notify} could not be told of feedback: {err}"
            self.host.logger.warning("%s", self._problem)
        else:
            self._problem = ""
