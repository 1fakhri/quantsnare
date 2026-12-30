"""Print a subnet's incentive and its validator's activity at past blocks. Reads only, no wallet.

    uv run python scripts/chain_incentive.py 8770300 8770600

Explains the zero incentive readings in evidence/testnet-803/ROUNDS.md. Needs a node that still has
the state at those blocks. last_epoch is the block of the last epoch: incentive only changes there.
"""

from __future__ import annotations

import argparse
import asyncio

import bittensor as bt


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("blocks", type=int, nargs="+")
    p.add_argument("--network", default="test")
    p.add_argument("--netuid", type=int, default=803)
    p.add_argument("--validator-uid", type=int, default=0)
    args = p.parse_args()
    client = bt.Client(args.network)
    await client.connect()
    try:
        for block in args.blocks:
            view = await client.at(block)
            mg = await view.subnets.metagraph(args.netuid, commitments=False)
            neurons = {n.uid: n for n in mg.neurons}
            v = neurons[args.validator_uid]
            inc = " ".join(f"{neurons[u].incentive:.4f}" for u in sorted(neurons))
            print(f"block {block}  last_epoch {mg.last_step}  validator active={v.active} "
                  f"last_weights={v.last_update}  incentive by uid: {inc}")
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
