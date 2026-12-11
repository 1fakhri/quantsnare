"""Thin async adapter over the bittensor 11.x Client. No round logic lives here (see validator.py)."""

from __future__ import annotations

import logging

import bittensor as bt

from .types import Neuron

log = logging.getLogger("quantsnare.chain")
CHANNEL = 0


def _split_axon(axon: str | None) -> tuple[str | None, int | None]:
    if not axon or ":" not in axon:
        return None, None
    ip, _, port = axon.rpartition(":")
    return ip, int(port)


def _normalize_hex(data: str) -> str:
    """Channel data comes back as 0x-hex when not valid UTF-8, else as the decoded text."""
    if data.startswith("0x"):
        return data[2:].lower()
    return data.encode().hex()


class Chain:
    """`wallet` signs everything: the coldkey pays commitments, the hotkey signs weights."""

    def __init__(self, wallet: bt.Wallet):
        self.wallet = wallet
        self._client: bt.Client | None = None
        self.last_reveal_round: int | None = None

    @property
    def client(self) -> bt.Client:
        if self._client is None:
            raise RuntimeError("Chain.connect() was not called")
        return self._client

    async def connect(self, network: str) -> None:
        self._client = bt.Client(network, fallback_endpoints=[], archive_endpoints=[])
        await self._client.connect()

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None

    async def block(self) -> int:
        return await self.client.block()

    async def commit_plan_hash(self, netuid: int, hex_hash: str) -> int:
        """Publish the plan hash on channel 0 (coldkey-signed, stored under this wallet's hotkey).

        Returns the block it was included in.
        """
        intent = bt.SetChannelCommitment(
            netuid=netuid, channel=CHANNEL, data=hex_hash, encoding="hex"
        )
        result = (await self.client.execute(intent, self.wallet)).raise_for_failure()
        if result.extrinsic_id:  # "block-index"
            return int(result.extrinsic_id.split("-")[0])
        return await self.block()

    async def read_plan_commitment(
        self, netuid: int, hotkey: str, block: int | None = None
    ) -> str | None:
        """Hex of the channel-0 commitment a hotkey published (keyed by hotkey), or None.

        `block` reads the state at that block (each round overwrites the commitment, so an
        older round is verified at its commit block; needs a node that still has that state).
        """
        return (await self.plan_commitment(netuid, hotkey, block))[0]

    async def plan_commitment(
        self, netuid: int, hotkey: str, block: int | None = None
    ) -> tuple[str | None, int | None]:
        """(hex, block it was committed at) of the channel-0 commitment, or (None, None).
        Raises when the node no longer has the state at `block` (pruned)."""
        view = self.client if block is None else await self.client.at(block)
        record = await view.read(
            "channel_commitment", netuid=netuid, channel=CHANNEL, hotkey_ss58=hotkey
        )
        if record is None or not record.data:
            return None, None
        committed = getattr(record, "block", None)
        return _normalize_hex(record.data), int(committed) if committed is not None else None

    async def serve_axon(self, netuid: int, ip: str, port: int, wallet=None) -> tuple[bool, str]:
        """Publish ip:port for `wallet`'s hotkey (default: this wallet). The chain rejects
        loopback IPs and rate-limits re-serving. Returns (success, message)."""
        result = await self.client.execute(
            bt.ServeAxon(netuid=netuid, ip=ip, port=port), wallet or self.wallet
        )
        return bool(result.success), str(result.message or "")

    async def miners(self, netuid: int) -> list[Neuron]:
        """Every neuron on the subnet (validators included; filter by stake)."""
        mg = await self.client.subnets.metagraph(netuid, commitments=False)
        if mg is None:
            return []
        out = []
        for n in mg.neurons:
            ip, port = _split_axon(n.axon)
            out.append(
                Neuron(n.uid, n.hotkey, n.coldkey, ip, port, n.validator_permit,
                       float(n.total_stake.alpha))
            )
        return out

    async def set_weights(self, netuid: int, weights: dict[int, float]) -> str:
        """Set weights (timelocked commit-reveal handled by the SDK). Returns the extrinsic id;
        the drand round the chain reveals them at is logged and kept in last_reveal_round."""
        intent = bt.SetWeights(netuid=netuid, weights=weights)
        result = (await self.client.execute(intent, self.wallet)).raise_for_failure()
        rr = (result.data or {}).get("reveal_round")
        self.last_reveal_round = int(rr) if rr is not None else None
        ref = result.extrinsic_id or result.block_hash or ""
        log.info("weights committed (%s) for %d uids; chain reveals them at drand round %s",
                 ref, len(weights), rr)
        return ref

    async def hyperparameters(self, netuid: int) -> dict:
        """Subnet hyperparameters as a flat name -> raw value dict ({} if the subnet is gone)."""
        return await self.client.read("subnet_hyperparameters", netuid=netuid) or {}

    async def incentive(self, netuid: int) -> dict[int, float]:
        mg = await self.client.subnets.metagraph(netuid, commitments=False)
        return {n.uid: n.incentive for n in mg.neurons} if mg else {}
