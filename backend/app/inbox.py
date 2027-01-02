"""Brain's questions in the suite's one inbox (AMY-261, ADR-0023).

A few of each person's open questions (the ones Brain most wants answered) are kept as notices
and served at ``/api/inbox`` for Home's inbox, where a short answer can be typed or the
question skipped. Once a question is answered, skipped or closed anywhere, its notice is done.
They're less urgent, so under the hub they wait for the daily digest unless the person wants
them right away.
"""

import logging
from pathlib import Path

from amy_common.identity import SERVICE, Actor, use
from amy_common.notify import Courier, Notices
from fastapi import HTTPException

from app.brain import OWNER, Brain, BrainError

log = logging.getLogger(__name__)

PER_PERSON = 5
ACTIONS = [{"id": "answer", "label": "Answer", "input": "text"}, {"id": "skip", "label": "Skip"}]


class BrainInbox:
    def __init__(self, brain: Brain, data_dir: Path, courier: Courier | None = None):
        self.b = brain
        self.notices = Notices(data_dir / "notices.db", "brain", courier=courier,
                               on_action=self.act)  # fmt: skip

    def whoami(self, request) -> str:
        return self.b.me()

    def _name(self, key: str) -> str | None:
        return self.b.owner_name() if key == OWNER else key

    async def scan(self) -> int:
        rows = self.b.db.rows(
            "SELECT id, owner, text, why, topic, weight FROM questions WHERE status = 'open' "
            "ORDER BY owner, weight DESC, created_at DESC"
        )
        keep: dict[str, list[dict]] = {}
        for r in rows:
            mine = keep.setdefault(r["owner"], [])
            if len(mine) < PER_PERSON:
                mine.append(r)
        wanted = {(o.lower(), f"q:{r['id']}") for o, qs in keep.items() for r in qs}
        added = 0
        for owner, qs in keep.items():
            for q in qs:
                notice = self.notices.record(owner, "question", q["text"][:200],
                                             q["why"] or "", link="/questions", importance="low",
                                             group=q["topic"] or "", source=f"q:{q['id']}",
                                             actions=ACTIONS)  # fmt: skip
                if notice is not None:
                    added += 1
                    await self.notices.deliver(self._name(owner) or owner, notice)
        for row in self.notices._rows(
            "SELECT user, source FROM notices WHERE source LIKE 'q:%' AND done_at IS NULL"
        ):
            if (row["user"].lower(), row["source"]) not in wanted:
                self.notices.close(row["source"], row["user"])
        return added

    async def act(self, user: str, notice: dict, action: str, text: str) -> str:
        qid = (notice.get("source") or "")[2:]
        name = self._name(user)
        token = use(Actor(name, "member") if name else SERVICE)
        try:
            if action == "answer":
                if not text:
                    raise HTTPException(422, "Write an answer, or skip the question.")
                self.b.answer(qid, text)
                return "answered"
            self.b.skip(qid)
            return "skipped"
        except BrainError as exc:
            raise HTTPException(getattr(exc, "status", 400), str(exc)) from exc
        finally:
            token.var.reset(token)

    async def run(self, seconds: float = 300) -> None:
        import asyncio

        while True:
            try:
                await self.scan()
            except Exception:  # noqa: BLE001
                log.exception("Putting Brain's questions in the inbox failed")
            await asyncio.sleep(seconds)
