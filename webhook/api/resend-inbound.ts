import type { VercelRequest, VercelResponse } from "@vercel/node";
import { Webhook } from "svix";
import { Redis } from "@upstash/redis";

const QUEUE_KEY = "resend:inbound:q";

// Svix verifies over the EXACT raw request bytes. @vercel/node's req.body is a
// lazily-parsed object for application/json; re-serializing it would not
// byte-match what Resend signed. Read the raw stream here and never touch
// req.body, which keeps the original bytes while leaving the response helpers
// (res.status/.json) intact — disabling Vercel helpers would remove those.
function readRawBody(req: VercelRequest): Promise<Buffer> {
  return new Promise((resolve, reject) => {
    const chunks: Uint8Array[] = [];
    req.on("data", (chunk: Uint8Array) => chunks.push(chunk));
    req.on("end", () => resolve(Buffer.concat(chunks)));
    req.on("error", reject);
  });
}

export default async function handler(
  req: VercelRequest,
  res: VercelResponse,
): Promise<void> {
  if (req.method !== "POST") {
    res.status(405).json({ error: "method not allowed" });
    return;
  }

  const secret = process.env.RESEND_WEBHOOK_SECRET;
  if (!secret) {
    res.status(500).json({ error: "server misconfigured" });
    return;
  }

  const rawBody = await readRawBody(req);

  let event: { type?: string; data?: { email_id?: string } };
  try {
    event = new Webhook(secret).verify(rawBody, {
      "svix-id": String(req.headers["svix-id"] ?? ""),
      "svix-timestamp": String(req.headers["svix-timestamp"] ?? ""),
      "svix-signature": String(req.headers["svix-signature"] ?? ""),
    }) as typeof event;
  } catch {
    res.status(401).json({ error: "invalid signature" });
    return;
  }

  if (event.type !== "email.received" || !event.data?.email_id) {
    res.status(200).json({ ok: true, ignored: true });
    return;
  }

  try {
    const redis = Redis.fromEnv();
    await redis.lpush(
      QUEUE_KEY,
      JSON.stringify({
        email_id: event.data.email_id,
        received_at: new Date().toISOString(),
      }),
    );
  } catch {
    // Non-2xx => Svix retries (at-least-once). Resend also retains the
    // email server-side, so nothing is lost.
    res.status(500).json({ error: "enqueue failed" });
    return;
  }

  res.status(200).json({ ok: true });
}
