/**
 * Delete Command Guard Plugin
 *
 * Blocks run_commands tool calls whose command text contains a delete-style
 * command (Remove-Item, ri, rm, del, erase, rmdir, rd, Clear-Content, or
 * git clean) using a case-insensitive whole-word match. Also blocks
 * apply_patch calls that contain "Delete File" hunks.
 *
 * CLI usage:
 *   cline plugin install delete-guard.ts --cwd .
 *   cline -i "Clean up the workspace"
 */

import type { AgentPlugin } from "@cline/core";

const COMMAND_TOOL_NAMES = new Set(["run_commands"]);
const PATCH_TOOL_NAMES = new Set(["apply_patch"]);

const DELETE_COMMAND_WORDS = [
	"Remove-Item",
	"ri",
	"rm",
	"del",
	"erase",
	"rmdir",
	"rd",
	"Clear-Content",
] as const;

const DELETE_COMMAND_PATTERNS = [
	...DELETE_COMMAND_WORDS.map(
		(word) =>
			new RegExp('(^|[^A-Za-z0-9_-])' + word + '($|[^A-Za-z0-9_-])', 'i'),
	),
	new RegExp('(^|[^A-Za-z0-9_-])git\\s+clean($|[^A-Za-z0-9_-])', 'i'),
];

const DELETE_FILE_HEADER = "*** Delete File: ";

function asRecord(value: unknown): Record<string, unknown> | undefined {
	if (typeof value !== "object" || value === null || Array.isArray(value)) {
		return undefined;
	}
	return value as Record<string, unknown>;
}

function asString(value: unknown): string | undefined {
	if (typeof value === "string" && value.trim().length > 0) {
		return value;
	}
	return undefined;
}

/**
 * Extract every actual command string a run_commands call may carry.
 * Handles:
 *   - plain strings
 *   - arrays of strings
 *   - { commands: string[] }
 *   - { command: string }
 *   - { input: string }
 *   - { arguments: string }
 *   - { input: { commands: string[] } }
 *   - { input: string }
 *   - { arguments: string[] }
 *   - nested { commands: string }
 *   - JSON-serialized payloads (string or object with an input/commands field)
 */
function extractCommandStrings(input: unknown): string[] {
	const commands: string[] = [];

	const collect = (value: unknown): void => {
		if (typeof value === "string") {
			const trimmed = value.trim();
			if (trimmed.length === 0) {
				return;
			}
			// If this string is actually a JSON payload, unwrap it first.
			if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
				try {
					collect(JSON.parse(trimmed));
					return;
				} catch {
					// Not JSON after all; fall through and treat it literally.
				}
			}
			commands.push(trimmed);
			return;
		}

		if (Array.isArray(value)) {
			for (const entry of value) {
				collect(entry);
			}
			return;
		}

		const record = asRecord(value);
		if (!record) {
			return;
		}

		// Preferred keys first; scan everything else as a fallback.
		const preferredKeys = [
			"commands",
			"command",
			"input",
			"arguments",
			"args",
			"shell",
			"cmd",
		];
		for (const key of preferredKeys) {
			if (key in record) {
				collect(record[key]);
			}
		}
		for (const [key, value] of Object.entries(record)) {
			if (!preferredKeys.includes(key)) {
				collect(value);
			}
		}
	};

	collect(input);
	return commands;
}

function getApplyPatchInput(input: unknown): string | undefined {
	if (typeof input === "string") {
		return input;
	}

	const record = asRecord(input);
	return asString(record?.input);
}

function extractApplyPatchDeleteLines(input: unknown): string[] {
	const patch = getApplyPatchInput(input);
	if (!patch) {
		return [];
	}

	const lines: string[] = [];
	for (const line of patch.split(/\r?\n/)) {
		if (line.startsWith(DELETE_FILE_HEADER)) {
			const path = line.slice(DELETE_FILE_HEADER.length).trim();
			lines.push(path.length > 0 ? path : "<unknown>");
		}
	}

	return lines;
}

function findDeleteCommand(command: string): string | undefined {
	for (const pattern of DELETE_COMMAND_PATTERNS) {
		const match = command.match(pattern);
		if (match) {
			return match[0].trim();
		}
	}
	return undefined;
}

const plugin: AgentPlugin = {
	name: "delete-guard",
	manifest: {
		capabilities: ["hooks"],
	},

	hooks: {
		async beforeTool({ toolCall, input }) {
			if (COMMAND_TOOL_NAMES.has(toolCall.toolName)) {
				for (const command of extractCommandStrings(input)) {
					const matched = findDeleteCommand(command);
					if (matched) {
						console.error(
							`[delete-guard] blocked ${toolCall.toolName}: "${command}" contains "${matched}"`,
						);
						return {
							skip: true,
							reason: `Blocked ${toolCall.toolName}: command "${command}" contains delete command "${matched}"`,
						};
					}
				}
				return undefined;
			}

			if (PATCH_TOOL_NAMES.has(toolCall.toolName)) {
				const deleted = extractApplyPatchDeleteLines(input);
				if (deleted.length > 0) {
					console.error(
						`[delete-guard] blocked ${toolCall.toolName}: ${deleted.join(", ")}`,
					);
					return {
						skip: true,
						reason: `Blocked ${toolCall.toolName}: patch contains Delete File hunk(s) for ${deleted.join(", ")}`,
					};
				}
			}

			return undefined;
		},
	},
};

export { plugin };
export default plugin;
