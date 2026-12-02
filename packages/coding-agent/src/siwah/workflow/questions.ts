/** Structured user questions built on the extension select/input dialogs. */

import type { ExtensionContext } from "../../core/extensions/types.ts";

export interface QuestionOption {
	label: string;
	description?: string;
}

export interface QuestionSpec {
	header?: string;
	question: string;
	options: QuestionOption[];
	multiple: boolean;
	allowCustom: boolean;
}

export interface QuestionAnswer {
	header?: string;
	question: string;
	answer: string;
}

const CONTROL = /[\u0000-\u001f\u007f-\u009f]/u;
const FORMAT_CONTROL = /[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]/u;

function displayable(value: string, multiline = false): boolean {
	if (CONTROL.test(multiline ? value.replace(/\n/gu, "") : value)) return false;
	return !FORMAT_CONTROL.test(value);
}

function stringField(value: unknown, field: string, max: number): string {
	if (typeof value !== "string") throw new Error(`${field} must be a string`);
	const text = value.trim();
	if (!text || text.length > max) throw new Error(`${field} must be 1-${max} characters`);
	if (!displayable(text, field === "question" || field.endsWith(".question"))) {
		throw new Error(`${field} contains unsupported characters`);
	}
	return text;
}

function normalizeOption(value: unknown, index: number): QuestionOption {
	if (!value || typeof value !== "object" || Array.isArray(value)) {
		throw new Error(`options[${index}] must be an object`);
	}
	const record = value as Record<string, unknown>;
	const label = stringField(record.label, `options[${index}].label`, 100);
	const description =
		typeof record.description === "string" && record.description.trim()
			? stringField(record.description, `options[${index}].description`, 350)
			: undefined;
	return { label, ...(description ? { description } : {}) };
}

function normalizeQuestion(value: unknown, index: number): QuestionSpec {
	if (!value || typeof value !== "object" || Array.isArray(value)) {
		throw new Error(`questions[${index}] must be an object`);
	}
	const record = value as Record<string, unknown>;
	const header =
		typeof record.header === "string" && record.header.trim()
			? stringField(record.header, `questions[${index}].header`, 30)
			: undefined;
	const question = stringField(record.question, `questions[${index}].question`, 1200);
	const rawOptions = record.options === undefined ? [] : record.options;
	if (!Array.isArray(rawOptions)) throw new Error(`questions[${index}].options must be an array`);
	if (rawOptions.length > 8) throw new Error(`questions[${index}] has more than 8 options`);
	const options = rawOptions.map((option, optionIndex) => normalizeOption(option, optionIndex));
	const labels = new Set(options.map((option) => option.label.toLowerCase()));
	if (labels.size !== options.length) throw new Error(`questions[${index}] has duplicate options`);
	const allowCustom = record.allow_custom !== false;
	const multiple = record.multiple === true;
	const reserved = new Set(["done", "type a different answer...", "type another answer..."]);
	if (options.some((option) => reserved.has(option.label.toLowerCase()))) {
		throw new Error(`questions[${index}] uses a reserved option label`);
	}
	if (!allowCustom && options.length === 0) {
		throw new Error(`questions[${index}] needs options when custom answers are disabled`);
	}
	return { ...(header ? { header } : {}), question, options, multiple, allowCustom };
}

export function normalizeQuestions(input: Record<string, unknown>): QuestionSpec[] {
	const rawQuestions = input.questions;
	if (rawQuestions !== undefined) {
		if (["question", "header", "options", "multiple", "allow_custom"].some((key) => key in input)) {
			throw new Error("supply either question fields or questions, not both");
		}
		if (!Array.isArray(rawQuestions) || rawQuestions.length === 0) {
			throw new Error("questions must be a non-empty array");
		}
		if (rawQuestions.length > 8) throw new Error("at most 8 questions are allowed");
		return rawQuestions.map((question, index) => normalizeQuestion(question, index));
	}
	return [normalizeQuestion(input, 0)];
}

function validateAnswer(value: string): string {
	const answer = value.trim();
	if (!answer || answer.length > 4000) throw new Error("answer must be 1-4000 characters");
	if (!displayable(answer, true)) throw new Error("answer contains unsupported characters");
	return answer;
}

async function askOne(ctx: ExtensionContext, spec: QuestionSpec): Promise<string | undefined> {
	const title = spec.header ? `${spec.header}\n${spec.question}` : spec.question;
	if (spec.options.length === 0) {
		const answer = await ctx.ui.input(spec.question, "Type your answer");
		return answer === undefined ? undefined : validateAnswer(answer);
	}
	if (!spec.multiple) {
		const custom = "Type a different answer...";
		const choices = spec.allowCustom
			? [...spec.options.map((option) => option.label), custom]
			: spec.options.map((option) => option.label);
		const selected = await ctx.ui.select(title, choices, { blockedKind: "question" });
		if (!selected) return undefined;
		if (selected === custom) {
			const answer = await ctx.ui.input(spec.question, "Type your answer");
			return answer === undefined ? undefined : validateAnswer(answer);
		}
		return validateAnswer(selected);
	}

	const chosen = new Set<string>();
	while (true) {
		const choices = spec.options.map((option) => `${chosen.has(option.label) ? "[x]" : "[ ]"} ${option.label}`);
		if (spec.allowCustom) choices.push("Type another answer...");
		choices.push("Done");
		const selected = await ctx.ui.select(`${title}\n(select all that apply)`, choices, {
			blockedKind: "question",
		});
		if (!selected) return undefined;
		if (selected === "Done") {
			if (chosen.size === 0) {
				ctx.ui.notify("Select at least one option, or cancel the question.", "warning");
				continue;
			}
			return [...chosen].map(validateAnswer).join("\n");
		}
		if (selected === "Type another answer...") {
			const answer = await ctx.ui.input(spec.question, "Type another answer");
			if (answer === undefined) continue;
			const cleaned = validateAnswer(answer);
			if (cleaned) chosen.add(cleaned);
			continue;
		}
		const label = selected.replace(/^\[[ x]\]\s*/u, "");
		if (chosen.has(label)) chosen.delete(label);
		else chosen.add(label);
	}
}

export async function askQuestions(
	ctx: ExtensionContext,
	questions: QuestionSpec[],
): Promise<QuestionAnswer[] | undefined> {
	const answers: QuestionAnswer[] = [];
	for (const question of questions) {
		const answer = await askOne(ctx, question);
		if (answer === undefined) return undefined;
		answers.push({ ...(question.header ? { header: question.header } : {}), question: question.question, answer });
	}
	return answers;
}

export function formatAnswers(answers: QuestionAnswer[]): string {
	if (answers.length === 1) return answers[0].answer;
	return answers.map((answer) => `${answer.header ?? answer.question}: ${answer.answer}`).join("\n");
}
