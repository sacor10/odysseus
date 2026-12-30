/** Heuristic for whether Odysseus treats a model as Agent-tool / web-search capable. */

const TOOL_KEYWORDS = [
  'gpt-4', 'gpt-5', 'gpt-o', 'claude', 'gemini', 'gemma',
  'qwen3', 'qwen35', 'qwen2.5', 'mixtral', 'mistral', 'ministral',
  'llama-3.1', 'llama-3.2', 'llama-3.3', 'llama-4',
  'llama3.1', 'llama3.2', 'llama3.3', 'llama4',
  'minimax', 'kimi', 'yi-', 'phi-3', 'phi-4', 'command-r',
  'glm-4', 'internlm', 'hermes', 'deepseek-v', 'deepseek-chat',
];

const NO_TOOL_KEYWORDS = [
  'deepseek-r1', 'gpt-oss', 'gemma-2', 'gemma2', 'gemma-3', 'gemma3',
];

export function modelToolSupport(name) {
  const model = String(name || '').toLowerCase();
  if (!model) {
    return {
      tools: false,
      search: false,
      label: 'Chat',
      title: 'Chat-only. Odysseus web search needs Agent mode, the web-search toggle, and a tool-capable model.',
    };
  }
  if (NO_TOOL_KEYWORDS.some(keyword => model.includes(keyword))) {
    return {
      tools: false,
      search: false,
      label: 'Chat',
      title: 'This model is treated as chat-only. Odysseus will not offer native Agent tools or web search unless tool support is overridden.',
    };
  }
  const tools = TOOL_KEYWORDS.some(keyword => model.includes(keyword));
  if (tools) {
    return {
      tools: true,
      search: true,
      label: 'Tools',
      title: 'Odysseus can use Agent tools with this model, including web search. Switch to Agent and turn on the web-search toggle.',
    };
  }
  return {
    tools: false,
    search: false,
    label: 'Chat',
    title: 'No Agent-tool match for this name. Odysseus may still chat with it, but web search and other tools are less reliable.',
  };
}
