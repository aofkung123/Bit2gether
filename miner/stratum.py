"""ไคลเอนต์ Stratum v1: คุยกับ pool ผ่าน TCP ส่ง JSON ทีละบรรทัด

ขั้นตอน
1. mining.subscribe      -> ได้ extranonce1 และขนาด extranonce2
2. mining.suggest_difficulty -> ขอ difficulty ต่ำ (CPU ช้า ถ้าไม่ขอจะไม่เจอ share เลย)
3. mining.authorize      -> ล็อกอินด้วย BTC address (เงินรางวัลจะเข้าที่นี่)
4. รอ mining.set_difficulty / mining.notify แล้วส่ง mining.submit เมื่อเจอ share
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable

log = logging.getLogger("stratum")


class StratumError(Exception):
    pass


class StratumClient:
    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str = "x",
        suggest_difficulty: float | None = None,
        user_agent: str = "helloBit/0.1",
    ):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.suggest_difficulty = suggest_difficulty
        self.user_agent = user_agent

        self.extranonce1 = ""
        self.extranonce2_size = 4
        self.difficulty = 1.0

        self.on_notify: Callable[[list], Awaitable[None] | None] | None = None
        self.on_difficulty: Callable[[float], Awaitable[None] | None] | None = None

        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._next_id = 1
        self._pending: dict[int, asyncio.Future] = {}

    # ---------- การเชื่อมต่อ ----------

    async def connect(self) -> None:
        log.info("เชื่อมต่อ %s:%s ...", self.host, self.port)
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), timeout=15
        )
        self._read_task = asyncio.create_task(self._read_loop())

        result = await self.call("mining.subscribe", [self.user_agent])
        # result = [[subscriptions...], extranonce1, extranonce2_size]
        if not (isinstance(result, list) and len(result) >= 3):
            raise StratumError(f"pool ไม่รับ subscribe: {result}")
        self.extranonce1 = result[1]
        self.extranonce2_size = int(result[2])
        log.info("subscribe สำเร็จ: extranonce1=%s extranonce2_size=%d", self.extranonce1, self.extranonce2_size)

        ok = await self.call("mining.authorize", [self.username, self.password])
        if not ok:
            raise StratumError("pool ปฏิเสธการ authorize (เช็ก BTC address)")
        log.info("authorize สำเร็จ: %s", self.username)

        if self.suggest_difficulty:
            # ต้องส่งหลัง authorize (ckpool และ pool.nerdminers.org จะไม่สนใจถ้าส่งก่อน)
            # pool ส่วนใหญ่ไม่ตอบกลับคำสั่งนี้ จึงไม่รอคำตอบ
            await self.send("mining.suggest_difficulty", [self.suggest_difficulty])

    async def close(self) -> None:
        if self._writer:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except Exception:
                pass
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(StratumError("ตัดการเชื่อมต่อ"))
        self._pending.clear()

    async def wait_closed(self) -> None:
        await self._read_task

    # ---------- ส่ง/รับข้อความ ----------

    async def send(self, method: str, params: list) -> int:
        msg_id = self._next_id
        self._next_id += 1
        line = json.dumps({"id": msg_id, "method": method, "params": params}) + "\n"
        log.debug(">> %s", line.strip())
        assert self._writer is not None
        self._writer.write(line.encode())
        await self._writer.drain()
        return msg_id

    async def call(self, method: str, params: list, timeout: float = 30) -> Any:
        fut = asyncio.get_running_loop().create_future()
        msg_id = self._next_id
        self._pending[msg_id] = fut
        await self.send(method, params)
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(msg_id, None)

    async def submit(self, job_id: str, extranonce2: str, ntime: str, nonce_hex: str) -> bool:
        return bool(await self.call("mining.submit", [self.username, job_id, extranonce2, ntime, nonce_hex]))

    async def _read_loop(self) -> None:
        assert self._reader is not None
        try:
            while True:
                raw = await self._reader.readline()
                if not raw:
                    log.warning("pool ปิดการเชื่อมต่อ")
                    break
                line = raw.decode(errors="replace").strip()
                if not line:
                    continue
                log.debug("<< %s", line)
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    log.warning("อ่าน JSON ไม่ได้: %s", line[:200])
                    continue
                await self._dispatch(msg)
        finally:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(StratumError("ตัดการเชื่อมต่อ"))

    async def _dispatch(self, msg: dict) -> None:
        method = msg.get("method")
        if method is None:
            fut = self._pending.get(msg.get("id"))
            if fut and not fut.done():
                if msg.get("error"):
                    fut.set_exception(StratumError(str(msg["error"])))
                else:
                    fut.set_result(msg.get("result"))
            return

        params = msg.get("params") or []
        if method == "mining.notify":
            if self.on_notify:
                r = self.on_notify(params)
                if asyncio.iscoroutine(r):
                    await r
        elif method == "mining.set_difficulty":
            self.difficulty = float(params[0])
            log.info("pool ตั้ง difficulty = %g", self.difficulty)
            if self.on_difficulty:
                r = self.on_difficulty(self.difficulty)
                if asyncio.iscoroutine(r):
                    await r
        elif method == "mining.set_extranonce":
            self.extranonce1 = params[0]
            self.extranonce2_size = int(params[1])
            log.info("pool เปลี่ยน extranonce1=%s", self.extranonce1)
        else:
            log.debug("ข้ามคำสั่งที่ไม่รู้จัก: %s", method)
