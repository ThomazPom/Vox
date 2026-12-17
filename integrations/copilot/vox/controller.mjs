import { spawn } from "node:child_process";
import { mkdir, readFile, rm } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const UUID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const ACTIONS = "/vox start | /vox send | /vox cancel | /vox display footer|desktop";
const LIMIT = 32_000;

function directory() {
    return process.platform === "win32"
        ? join(process.env.LOCALAPPDATA, "Vox", "copilot-captions")
        : join(homedir(), ".local", "state", "vox", "copilot-captions");
}

function argv(value) {
    return Array.isArray(value) && value.length > 0 && value[0] !== ""
        && value.every(arg => typeof arg === "string" && !arg.includes("\0"));
}

async function loadSettings() {
    try {
        return JSON.parse(await readFile(new URL("./config.json", import.meta.url), "utf8"));
    } catch (error) {
        if (error.code === "ENOENT") throw new Error("create config.json in the Vox extension directory");
        throw error;
    }
}

export function createController(session, {
    load = loadSettings, captionDirectory = directory(), launch = spawn,
} = {}) {
    if (!UUID.test(session.sessionId)) throw new Error("invalid Copilot session ID");
    const caption = join(captionDirectory, `${session.sessionId.toLowerCase()}.json`);
    const log = text => session.log(`Vox: ${text}`, { ephemeral: true });
    const report = error => { void log(error.message).catch(console.error); };
    let active;
    let display;
    let nextId = 0;
    let disposed = false;

    function finish(take, action) {
        if (take.action) {
            if (action === "cancel") take.action = "cancel";
            return;
        }
        take.action = action;
        if (!take.child.stdin.destroyed && !take.child.stdin.writableEnded) {
            take.child.stdin.end(`${JSON.stringify({ event: action, id: take.id, source: take.source })}\n`);
        }
    }

    async function closed(take, code) {
        clearTimeout(take.timeout);
        try {
            await rm(caption, { force: true });
            if (disposed || take.action === "cancel") return;
            if (take.error) throw take.error;
            if (code !== 0) throw new Error(take.diagnostic.trim().slice(-600) || `recorder exited (${code})`);
            if (take.action !== "up") throw new Error("recorder stopped before an explicit send");
            const prompt = take.text.trim();
            if (prompt) await session.send({ prompt, mode: "enqueue" });
            else await log("no speech was transcribed");
        } finally {
            if (active === take) active = undefined;
        }
    }

    async function start() {
        const config = await load();
        if (!config || !argv(config.backend) || typeof config.source !== "string" || !config.source.trim()) {
            throw new Error("config.json must provide backend argv and a microphone source");
        }
        const env = { ...process.env };
        if ((display ?? config.display ?? "footer") === "footer") {
            const python = config.python ?? (process.platform === "win32" ? ["py.exe", "-3.12"] : ["python3"]);
            if (!argv(python)) throw new Error("python must be a command argument array");
            await mkdir(captionDirectory, { recursive: true, mode: 0o700 });
            env.VOX_RIBBON = JSON.stringify([...python,
                fileURLToPath(new URL("./caption.py", import.meta.url)), "write"]);
            env.VOX_CAPTION_PATH = caption;
        } else {
            env.VOX_RIBBON = Array.isArray(config.desktop)
                ? JSON.stringify(config.desktop) : config.desktop ?? "auto";
        }
        if (disposed) return;
        const [program, ...args] = config.backend;
        const child = launch(program, args, { env, windowsHide: true, stdio: ["pipe", "pipe", "pipe"] });
        const take = active = { child, id: ++nextId, source: config.source, text: "", diagnostic: "" };
        child.on("error", error => { take.error ??= error; });
        child.stdin.on("error", error => { take.error ??= error; });
        child.stdout.setEncoding("utf8").on("data", chunk => {
            take.text += chunk;
            if (take.text.length > LIMIT) {
                take.text = "";
                take.error ??= new Error("recorder transcript exceeded the limit");
                finish(take, "cancel");
                report(take.error);
            }
        });
        child.stderr.setEncoding("utf8").on("data", chunk => {
            take.diagnostic = (take.diagnostic + chunk).slice(-2000);
        });
        child.once("close", code => { void closed(take, code).catch(report); });
        take.timeout = setTimeout(() => {
            finish(take, "cancel");
            report(new Error("recording timed out"));
        }, 300_000).unref();
        child.stdin.write(`${JSON.stringify({ event: "down", id: take.id, source: take.source })}\n`);
    }

    let queue = Promise.resolve();
    return {
        handle(args) {
            const request = queue.then(async () => {
                if (disposed) return;
                const words = args.trim().split(/\s+/);
                if (words[0] === "display" && words.length === 2 && ["footer", "desktop"].includes(words[1])) {
                    if (active) throw new Error("finish the current take before switching display");
                    display = words[1];
                    await log(`display: ${display}`);
                } else if (words.length === 1 && words[0] === "start") {
                    if (active) throw new Error("a take is already active");
                    await start();
                    await log("opening microphone; wait for the Listening indicator");
                } else if (words.length === 1 && ["send", "cancel"].includes(words[0])) {
                    if (!active) throw new Error("no active take");
                    finish(active, words[0] === "send" ? "up" : "cancel");
                } else {
                    await log(ACTIONS);
                }
            });
            queue = request.catch(() => {});
            return request;
        },
        dispose() {
            disposed = true;
            if (active) finish(active, "cancel");
        },
    };
}
