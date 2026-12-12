/**
 * Test-only signer: btauth/1 headers signed in TS with a dev-URI keypair (default: the public
 * demo hotkey). The verifier itself is pinned to the Python SDK by lib/fixtures/btauth-sdk.json.
 */
import {
  cryptoWaitReady,
  encodeAddress,
  keyExtractPath,
  keyFromPath,
  mnemonicToMiniSecret,
  sr25519PairFromSeed,
  sr25519Sign,
} from "@polkadot/util-crypto";
import { buildPayload, DEMO_HOTKEY_URI } from "./btauth";

/** Substrate's public development phrase (the root of //Alice, //Bob, … and of the demo hotkey). */
const DEV_PHRASE = "bottom drive obey lake curtain smoke basket hold race lonely fit walk";

async function pairFromUri(uri: string) {
  await cryptoWaitReady();
  const root = sr25519PairFromSeed(mnemonicToMiniSecret(DEV_PHRASE));
  return keyFromPath(root, keyExtractPath(uri).path, "sr25519");
}

export async function demoAddress(uri = DEMO_HOTKEY_URI): Promise<string> {
  return encodeAddress((await pairFromUri(uri)).publicKey, 42);
}

let lastNonce = 0n;

/** A fresh, strictly increasing nanosecond nonce (two requests in the same ms still differ). */
function freshNonce(): bigint {
  const t = BigInt(Date.now()) * 1_000_000n;
  lastNonce = t > lastNonce ? t : lastNonce + 1n;
  return lastNonce;
}

export async function signRequest(opts: {
  method: string;
  target: string;
  receiver: string;
  uri?: string;
  nonce?: bigint;
  body?: Uint8Array;
}): Promise<Record<string, string>> {
  const pair = await pairFromUri(opts.uri ?? DEMO_HOTKEY_URI);
  const sender = encodeAddress(pair.publicKey, 42);
  const nonce = opts.nonce ?? freshNonce();
  const payload = buildPayload({
    scheme: "sr25519",
    method: opts.method,
    target: opts.target,
    body: opts.body ?? new Uint8Array(),
    nonce,
    sender,
    receiver: opts.receiver,
  });
  const sig = sr25519Sign(payload, pair);
  return {
    "X-Bittensor-Version": "1",
    "X-Bittensor-Hotkey": sender,
    "X-Bittensor-Nonce": String(nonce),
    "X-Bittensor-Signature": "0x" + Buffer.from(sig).toString("hex"),
    "X-Bittensor-Receiver": opts.receiver,
  };
}
