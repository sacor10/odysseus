export function parseEvents(stream) {
  return stream.replaceAll('\r\n', '\n').split('\n\n').flatMap(frame => {
    const lines = frame.split('\n');
    const eventName = lines.find(line => line.startsWith('event:'))?.slice(6).trim();
    const data = lines.filter(line => line.startsWith('data:'))
      .map(line => line.slice(5).trimStart()).join('\n');
    if (!data || data === '[DONE]') {
      return eventName === 'error' ? [{ type: 'error' }] : [];
    }
    try {
      const event = JSON.parse(data);
      return [{ ...event, ...(eventName === 'error' ? { type: 'error' } : {}) }];
    } catch {
      return [{ type: 'invalid_sse' }];
    }
  });
}

export function visibleAnswer(events) {
  return events.filter(event => event.type === 'final_response')
    .map(event => event.content || '').join('')
    || events.filter(event => typeof event.delta === 'string' && !event.thinking)
      .map(event => event.delta).join('');
}

function successfulToolOutputs(events, tool) {
  return events.filter(event => event.type === 'tool_output' && event.tool === tool
    && event.exit_code === 0 && !event.error && !event.blocked
    && event.execution_attempted !== false && typeof event.output === 'string'
    && event.output.trim());
}

export function workspaceAnswerMatchesTool(answer, events) {
  const normalize = value => value.trim().replace(/\s+/g, ' ');
  return successfulToolOutputs(events, 'get_workspace')
    .some(event => normalize(answer) === normalize(event.output));
}

export function newsAnswerHasSearchSource(answer, events) {
  const links = text => (text.match(/https?:\/\/[^\s)>\]"}]+/gi) || [])
    .map(link => link.replace(/[.,;]+$/, ''));
  const returnedLinks = new Set(successfulToolOutputs(events, 'web_search')
    .filter(event => event.evidence_status !== 'empty')
    .flatMap(event => links(event.output)));
  return links(answer).some(link => returnedLinks.has(link));
}
