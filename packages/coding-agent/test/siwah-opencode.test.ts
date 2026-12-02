import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { type Api, createModels, InMemoryCredentialStore, type Model, normalizeContext } from "@zidanmubarak/siwah-ai";
import { opencodeGoProvider } from "@zidanmubarak/siwah-ai/providers/opencode-go";
import { afterEach, describe, expect, it } from "vitest";
import { getClientIdentity } from "../src/core/client-identity.ts";

interface CapturedRequest {
	userAgent: string | undefined;
	session: string | undefined;
	client: string | undefined;
	body: string;
}

function startServer(): Promise<{ url: string; requests: CapturedRequest[]; close: () => Promise<void> }> {
	const requests: CapturedRequest[] = [];
	const server = createServer((req: IncomingMessage, res: ServerResponse) => {
		let body = "";
		req.setEncoding("utf8");
		req.on("data", (chunk: string) => {
			body += chunk;
		});
		req.on("end", () => {
			requests.push({
				userAgent: req.headers["user-agent"],
				session: req.headers["x-opencode-session"] as string | undefined,
				client: req.headers["x-opencode-client"] as string | undefined,
				body,
			});
			res.writeHead(200, { "content-type": "text/event-stream" });
			const chunk = (choices: unknown[]) =>
				JSON.stringify({
					id: "chatcmpl-test",
					object: "chat.completion.chunk",
					created: 0,
					model: "test-model",
					choices,
				});
			res.write(
				`data: ${chunk([{ index: 0, delta: { role: "assistant", content: "ok" }, finish_reason: null }])}\n\n`,
			);
			res.write(`data: ${chunk([{ index: 0, delta: {}, finish_reason: "stop" }])}\n\n`);
			res.write("data: [DONE]\n\n");
			res.end();
		});
	});
	return new Promise((resolve) => {
		server.listen(0, "127.0.0.1", () => {
			const address = server.address();
			const port = typeof address === "object" && address ? address.port : 0;
			resolve({
				url: `http://127.0.0.1:${port}/v1`,
				requests,
				close: () => new Promise((done) => server.close(() => done())),
			});
		});
	});
}

const model = (baseUrl: string): Model<Api> => ({
	id: "test-model",
	name: "OpenCode Go Test Model",
	api: "openai-completions",
	provider: "opencode-go",
	baseUrl,
	reasoning: false,
	input: ["text"],
	cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
	contextWindow: 100_000,
	maxTokens: 1_000,
});

const userMessage = normalizeContext({
	messages: [{ role: "user", content: "hello", timestamp: 0 }],
});

describe("siwah OpenCode Go requests", () => {
	let server: Awaited<ReturnType<typeof startServer>>;

	afterEach(async () => {
		await server?.close();
	});

	it("sends a siwah User-Agent and a stable session header per conversation", async () => {
		server = await startServer();
		const credentials = new InMemoryCredentialStore();
		await credentials.modify("opencode-go", async () => ({ type: "api_key", key: "test-key" }));
		const models = createModels({ credentials, identity: getClientIdentity() });
		models.setProvider(opencodeGoProvider());

		const request = (sessionId: string) => models.stream(model(server.url), userMessage, { sessionId }).result();

		await request("conversation-a");
		await request("conversation-a");
		await request("conversation-b");

		expect(server.requests).toHaveLength(3);
		expect(server.requests[0].userAgent).toMatch(/^siwah\/2\.0\.0-dev\.0 /);
		expect(server.requests[0].client).toBe("siwah");
		expect(server.requests[0].session).toBe("conversation-a");
		expect(server.requests[1].session).toBe("conversation-a");
		expect(server.requests[2].session).toBe("conversation-b");
		expect(server.requests[0].body).toContain("hello");
	});
});
