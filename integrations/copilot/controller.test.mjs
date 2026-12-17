import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import test from "node:test";
import { createController } from "./vox/controller.mjs";

const backend = `
let input = "";
process.stdin.setEncoding("utf8").on("data", chunk => input += chunk);
process.stdin.on("end", () => {
    const [press, release] = input.trim().split("\\n").map(line => JSON.parse(line));
    if (press.event !== "down" || press.id !== release.id || press.source !== release.source) {
        process.exitCode = 1;
    } else {
        process.stdout.write("Dictée témoin\\n");
    }
});
`;

async function fixture(t) {
    const captionDirectory = await mkdtemp(join(tmpdir(), "vox-controller-"));
    const sent = [];
    const session = {
        sessionId: "12345678-1234-1234-1234-123456789abc",
        async log() {},
        async send(prompt) { sent.push(prompt); },
    };
    const controller = createController(session, {
        captionDirectory,
        load: async () => ({ backend: [process.execPath, "-e", backend], source: "fixture" }),
    });
    t.after(async () => {
        controller.dispose();
        await rm(captionDirectory, { recursive: true, force: true });
    });
    return { controller, sent };
}

async function until(predicate) {
    for (let i = 0; i < 100; i++) {
        if (await predicate()) return;
        await sleep(20);
    }
    assert.fail("backend did not close");
}

test("only explicit send forwards finalized text to the current session", async t => {
    const { controller, sent } = await fixture(t);
    await controller.handle("start");
    await assert.rejects(controller.handle("start"), /already active/);
    assert.deepEqual(sent, []);
    await controller.handle("send");
    await until(() => sent.length === 1);
    assert.deepEqual(sent, [{ prompt: "Dictée témoin", mode: "enqueue" }]);
});

test("cancelling while the recorder finalizes discards even a nonempty result", async t => {
    const { controller, sent } = await fixture(t);
    await controller.handle("display desktop");
    await controller.handle("start");
    await controller.handle("send");
    await controller.handle("cancel");
    await until(async () => {
        try {
            await controller.handle("display footer");
            return true;
        } catch (error) {
            assert.match(error.message, /current take/);
            return false;
        }
    });
    assert.deepEqual(sent, []);
});
