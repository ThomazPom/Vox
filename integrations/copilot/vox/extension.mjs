import { joinSession } from "@microsoft/copilot-sdk/extension";
import { readFile } from "node:fs/promises";
import { createController } from "./controller.mjs";

const manifest = JSON.parse(await readFile(new URL("./extension.json", import.meta.url), "utf8"));
let controller;
const session = await joinSession({
    interaction: {
        commands: manifest.commands.map(command => ({
            ...command,
            handler: async ({ args }) => {
                try {
                    await controller.handle(args);
                } catch (error) {
                    await session.log(`Vox: ${error.message}`, { level: "error", ephemeral: true });
                }
            },
        })),
    },
});
controller = createController(session);
session.on("session.shutdown", () => controller.dispose());
