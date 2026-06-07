import { describe, it, expect, vi, beforeEach } from "vitest";
import { Readable } from "node:stream";

const lpush = vi.fn();
vi.mock("@upstash/redis", () => ({
  Redis: class {
    static fromEnv() {
      return { lpush };
    }
  },
}));

const verify = vi.fn();
vi.mock("svix", () => ({
  Webhook: class {
    constructor(_s: string) {}
    verify(payload: string, _h: Record<string, string>) {
      return verify(payload);
    }
  },
}));

import handler from "./resend-inbound";

function mockRes() {
  const res: any = {};
  res.statusCode = 0;
  res.body = undefined;
  res.status = (c: number) => {
    res.statusCode = c;
    return res;
  };
  res.json = (b: unknown) => {
    res.body = b;
    return res;
  };
  res.end = () => res;
  return res;
}

function req(body: unknown, headers: Record<string, string> = {}) {
  const raw = typeof body === "string" ? body : JSON.stringify(body);
  const stream = Readable.from([Buffer.from(raw)]) as any;
  stream.method = "POST";
  stream.headers = {
    "svix-id": "1",
    "svix-timestamp": "2",
    "svix-signature": "v1,x",
    ...headers,
  };
  return stream;
}

beforeEach(() => {
  lpush.mockReset();
  verify.mockReset();
  process.env.RESEND_WEBHOOK_SECRET = "whsec_test";
});

describe("resend-inbound webhook", () => {
  it("rejects a bad signature with 401 and does not enqueue", async () => {
    verify.mockImplementation(() => {
      throw new Error("bad signature");
    });
    const res = mockRes();
    await handler(req({ type: "email.received", data: { email_id: "e1" } }), res);
    expect(res.statusCode).toBe(401);
    expect(lpush).not.toHaveBeenCalled();
  });

  it("enqueues email_id for a valid email.received and returns 200", async () => {
    verify.mockReturnValue({ type: "email.received", data: { email_id: "e1" } });
    const res = mockRes();
    await handler(req({ type: "email.received", data: { email_id: "e1" } }), res);
    expect(res.statusCode).toBe(200);
    expect(lpush).toHaveBeenCalledTimes(1);
    expect(lpush.mock.calls[0][0]).toBe("resend:inbound:q");
    const pushed = JSON.parse(lpush.mock.calls[0][1] as string);
    expect(pushed).toEqual({ email_id: "e1", received_at: expect.any(String) });
  });

  it("ignores non-email.received events with 200 and no enqueue", async () => {
    verify.mockReturnValue({ type: "email.delivered", data: {} });
    const res = mockRes();
    await handler(req({ type: "email.delivered", data: {} }), res);
    expect(res.statusCode).toBe(200);
    expect(lpush).not.toHaveBeenCalled();
  });

  it("returns 500 when enqueue fails (Svix will retry)", async () => {
    verify.mockReturnValue({ type: "email.received", data: { email_id: "e2" } });
    lpush.mockRejectedValueOnce(new Error("upstash down"));
    const res = mockRes();
    await handler(req({ type: "email.received", data: { email_id: "e2" } }), res);
    expect(res.statusCode).toBe(500);
  });

  it("passes the exact raw bytes to verify, not re-serialized JSON", async () => {
    const rawPayload = '{"data":{"email_id":"e9"},"type":"email.received"}';
    verify.mockReturnValue({ type: "email.received", data: { email_id: "e9" } });
    const res = mockRes();
    await handler(req(rawPayload), res);
    expect(verify).toHaveBeenCalledWith(Buffer.from(rawPayload));
    expect(res.statusCode).toBe(200);
    expect(lpush).toHaveBeenCalledWith(
      "resend:inbound:q",
      expect.stringContaining("e9"),
    );
  });
});
