import test from 'node:test';
import assert from 'node:assert/strict';
import { newsAnswerHasSearchSource, parseEvents, visibleAnswer, workspaceAnswerMatchesTool } from '../scripts/first-run-sse.mjs';

test('stream errors remain errors even after visible output', () => {
  const events = parseEvents('data: {"delta":"84"}\r\n\r\nevent: error\r\ndata: {"error":"failed"}\r\n\r\ndata: [DONE]\r\n\r\n');
  assert.equal(visibleAnswer(events), '84');
  assert.ok(events.some(event => event.type === 'error'));
});

test('hidden reasoning is not counted as an answer', () => {
  const events = parseEvents('data: {"delta":"84","thinking":true}\n\ndata: [DONE]\n\n');
  assert.equal(visibleAnswer(events), '');
});

test('final response takes precedence over intermediate text', () => {
  const events = parseEvents('data: {"delta":"draft"}\n\ndata: {"type":"final_response","content":"answer"}\n\n');
  assert.equal(visibleAnswer(events), 'answer');
});

test('workspace answer requires successful observable tool output and matches it', () => {
  const output = 'No workspace is set. File tools use the default allowed roots.';
  const event = { type: 'tool_output', tool: 'get_workspace', exit_code: 0, output };
  assert.equal(workspaceAnswerMatchesTool(output, [event]), true);
  assert.equal(workspaceAnswerMatchesTool(output, []), false);
  assert.equal(workspaceAnswerMatchesTool(output, [{ ...event, exit_code: 1 }]), false);
  assert.equal(workspaceAnswerMatchesTool(output, [{ ...event, execution_attempted: false }]), false);
  assert.equal(workspaceAnswerMatchesTool('The workspace is C:\\invented', [event]), false);
});

test('news source must exactly match a successful search result', () => {
  const event = { type: 'tool_output', tool: 'web_search', exit_code: 0,
    output: 'Source: https://news.example/article' };
  assert.equal(newsAnswerHasSearchSource('See https://news.example/article.', [event]), true);
  assert.equal(newsAnswerHasSearchSource('See https://news.example', [event]), false);
  assert.equal(newsAnswerHasSearchSource('See https://news.example/article', [{ ...event, exit_code: 2 }]), false);
  assert.equal(newsAnswerHasSearchSource('See https://news.example/article', [{ ...event, evidence_status: 'empty' }]), false);
});
