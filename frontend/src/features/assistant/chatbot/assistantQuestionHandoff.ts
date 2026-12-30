const STORAGE_KEY = "noldaga.assistant-home-question";

export const HOME_ASSISTANT_HREF = "/assistant?from=home";

let pendingInMemory: string | undefined;

export function rememberHomeAssistantQuestion(question: string) {
  try {
    window.sessionStorage.setItem(STORAGE_KEY, question);
    pendingInMemory = undefined;
  } catch {
    pendingInMemory = question;
  }
}

export function takeHomeAssistantQuestion(): string | undefined {
  const memory = pendingInMemory;
  pendingInMemory = undefined;
  let stored: string | null = null;
  try {
    stored = window.sessionStorage.getItem(STORAGE_KEY);
    window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    stored = null;
  }
  const question = (memory ?? stored)?.trim();
  return question && question.length <= 500 ? question : undefined;
}
