"""Retain receipts for the original driver's committed writes during a Web turn."""
from __future__ import annotations

from langgraph.checkpoint.base import WRITES_IDX_MAP
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from core.retail_web_attempt import current_attempt


class AttemptTrackingSaver(AsyncSqliteSaver):
    async def aput(self, config, checkpoint, metadata, new_versions):
        web = current_attempt.get()
        try:
            result = await super().aput(config, checkpoint, metadata, new_versions)
        except BaseException:
            if web:
                web.graph_fail = True
            raise
        if web:
            old = config["configurable"]
            web.checkpointer_ids.append((str(old["thread_id"]), old["checkpoint_ns"], checkpoint["id"],
                                         old.get("checkpoint_id")))
        return result

    async def aput_writes(self, config, writes, task_id, task_path=""):
        web = current_attempt.get()
        try:
            await super().aput_writes(config, writes, task_id, task_path)
            if web:
                key = config["configurable"]
                replace = all(c in WRITES_IDX_MAP for c, _ in writes)
                for index, (channel, value) in enumerate(writes):
                    kind, data = self.serde.dumps_typed(value)
                    ident = (str(key["thread_id"]), key["checkpoint_ns"], key["checkpoint_id"], task_id,
                             WRITES_IDX_MAP.get(channel, index))
                    web.graph_writes.append((ident, (task_path, channel, kind, data), replace))
        except BaseException:
            if web:
                web.graph_fail = True
            raise
