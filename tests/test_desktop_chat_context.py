import json

import pytest

import routes.chat_routes as chat_routes


def test_executable_context_only_for_local_desktop_question(monkeypatch):
    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "1")
    monkeypatch.setattr(chat_routes.sys, "frozen", True, raising=False)
    monkeypatch.setattr(chat_routes.sys, "executable", r"C:\Apps\Odysseus.exe")
    question = "What is the full file location of your Odysseus executable?"
    local = [("http://127.0.0.1:8000/v1/chat/completions", "model", {})]
    cloud = [("https://provider.example/v1/chat/completions", "model", {})]
    assert r"C:\Apps\Odysseus.exe" in chat_routes._desktop_executable_context(question, local)["content"]
    assert chat_routes._desktop_executable_context(question, cloud) is None
    assert chat_routes._desktop_executable_context(question, local + cloud) is None
    assert chat_routes._desktop_executable_context("What is the weather?", local) is None
    assert chat_routes._desktop_executable_answer(question, local).endswith(r"C:\Apps\Odysseus.exe")
    assert chat_routes._desktop_executable_answer(question, cloud) is None
    assert chat_routes._desktop_executable_answer(question + " Also tell me the version.", local) is None
    monkeypatch.setattr(chat_routes.sys, "frozen", False)
    assert chat_routes._desktop_executable_context(question, local) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("search_event", [
    None,
    {"type": "tool_output", "tool": "web_search", "exit_code": 0, "evidence_status": "empty"},
    {"type": "tool_output", "tool": "web_search", "exit_code": 1, "evidence_status": "available",
     "output": "https://example.org/news"},
    {"type": "tool_output", "tool": "web_search", "exit_code": 0, "evidence_status": "available",
     "output": "https://example.org/news", "execution_attempted": False},
])
async def test_desktop_news_guard_replaces_unverified_answer_and_metrics(search_event):
    async def stream():
        yield 'data: {"delta":"Invented headline."}\n\n'
        if search_event:
            yield "data: " + json.dumps(search_event) + "\n\n"
        yield 'data: {"type":"metrics","data":{"round_texts":["Invented headline."]}}\n\n'
        yield 'data: [DONE]\n\n'

    raw = [chunk async for chunk in chat_routes._guard_desktop_news_stream(stream(), enabled=True)]
    assert "Invented headline." not in "".join(raw)
    events = [json.loads(chunk[6:]) for chunk in raw if chunk.startswith("data: {")]
    assert "cannot verify" in next(event["content"] for event in events if event.get("type") == "final_response")
    assert "cannot verify" in next(event["data"]["round_texts"][0] for event in events if event.get("type") == "metrics")


@pytest.mark.asyncio
async def test_desktop_news_guard_preserves_successful_search_and_approval():
    async def searched():
        for event in [
            {"type": "tool_output", "tool": "web_search", "exit_code": 0,
             "evidence_status": "available", "output": "https://example.org/news"},
            {"type": "final_response", "content": "Source: https://example.org/news"},
            {"type": "metrics", "data": {}},
        ]:
            yield "data: " + json.dumps(event) + "\n\n"
        yield "data: [DONE]\n\n"

    raw = [chunk async for chunk in chat_routes._guard_desktop_news_stream(searched(), enabled=True)]
    assert "Source: https://example.org/news" in "".join(raw)
    assert "cannot verify" not in "".join(raw)

    async def approval():
        yield 'data: {"delta":"May I proceed?"}\n\n'
        yield 'data: {"type":"ask_user","data":{"question":"May I proceed?"}}\n\n'
        yield 'data: {"type":"metrics","data":{}}\n\n'
        yield 'data: [DONE]\n\n'

    raw = [chunk async for chunk in chat_routes._guard_desktop_news_stream(approval(), enabled=True)]
    assert "May I proceed?" in "".join(raw)
    assert "cannot verify" not in "".join(raw)


@pytest.mark.asyncio
async def test_desktop_news_guard_requires_executed_search_for_sources():
    async def stream(success):
        yield 'data: {"type":"web_sources","data":[{"url":"https://example.org/news"}]}\n\n'
        if success:
            yield 'data: {"type":"tool_output","tool":"web_search","exit_code":0}\n\n'
        yield 'data: {"delta":"News result: https://example.org/news"}\n\n'
        yield 'data: [DONE]\n\n'

    failed = [chunk async for chunk in chat_routes._guard_desktop_news_stream(stream(False), enabled=True)]
    assert "cannot verify" in "".join(failed)
    assert "News result:" not in "".join(failed)
    assert "web_sources" not in "".join(failed)
    passed = [chunk async for chunk in chat_routes._guard_desktop_news_stream(stream(True), enabled=True)]
    assert "News result: https://example.org/news" in "".join(passed)


@pytest.mark.asyncio
async def test_desktop_news_guard_rejects_source_not_returned_by_search():
    async def stream():
        yield ('data: {"type":"tool_output","tool":"web_search","exit_code":0,'
               '"evidence_status":"available","output":"https://example.org/actual"}\n\n')
        yield 'data: {"delta":"Invented source: https://example.org/fake"}\n\n'
        yield 'data: {"type":"metrics","data":{"round_texts":["Invented source"]}}\n\n'
        yield 'data: [DONE]\n\n'

    raw = [chunk async for chunk in chat_routes._guard_desktop_news_stream(stream(), enabled=True)]
    assert "Invented source" not in "".join(raw)
    assert "could not produce an answer with verified source links" in "".join(raw)


@pytest.mark.asyncio
async def test_desktop_news_guard_does_not_hide_provider_error():
    async def stream():
        yield 'data: {"delta":"Invented headline."}\n\n'
        yield 'event: error\ndata: {"error":"provider failed"}\n\n'
        yield 'data: [DONE]\n\n'

    raw = [chunk async for chunk in chat_routes._guard_desktop_news_stream(stream(), enabled=True)]
    assert "provider failed" in "".join(raw)
    assert "Invented headline." not in "".join(raw)
    assert "cannot verify" not in "".join(raw)


@pytest.mark.asyncio
async def test_desktop_news_guard_does_not_finalize_on_intermediate_teacher_metrics():
    async def stream():
        yield 'data: {"delta":"Invented headline."}\n\n'
        yield 'data: {"type":"metrics","teacher":true,"data":{"round_texts":["Invented headline."]}}\n\n'
        yield 'data: {"delta":"More invented news."}\n\n'
        yield 'data: {"type":"metrics","data":{}}\n\n'
        yield 'data: [DONE]\n\n'

    raw = [chunk async for chunk in chat_routes._guard_desktop_news_stream(stream(), enabled=True)]
    assert "Invented" not in "".join(raw)
    assert "invented" not in "".join(raw)
    assert "cannot verify" in "".join(raw)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["chat", "agent"])
async def test_desktop_news_route_does_not_render_or_save_invented_answer(monkeypatch, mode):
    from tests.test_foreground_model_routing import _RouteRequest, _chat_stream_endpoint

    message = "What is happening today? Search for recent news and include source links."
    captured = {}
    endpoint = _chat_stream_endpoint(
        monkeypatch, mode, captured, capture_completion=True,
        endpoint_url="http://127.0.0.1:8000/v1",
        agent_chunks=[
            'data: {"delta":"Invented headline."}\n\n',
            'data: {"type":"tool_output","tool":"web_search","exit_code":0,'
            '"evidence_status":"empty","output":"No results"}\n\n',
            'data: {"type":"metrics","data":{"round_texts":["Invented headline."],"tool_events":[]}}\n\n',
            'data: [DONE]\n\n',
        ],
    )
    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "1")
    monkeypatch.setattr(chat_routes, "coerce_message_and_session", lambda *args, **kwargs: (message, "session-1"))
    request = _RouteRequest(mode)
    request._form.update({"message": message, "allow_web_search": "true"})
    response = await endpoint(request)
    raw = [chunk async for chunk in response.body_iterator]
    assert "agent" in captured
    assert "Invented headline." not in "".join(raw)
    assert "cannot verify" in "".join(raw)
    assert "cannot verify" in captured["saved"][0][0][3]


@pytest.mark.asyncio
@pytest.mark.parametrize("auto_escalate", [False, True])
async def test_desktop_executable_location_uses_runtime_path_in_chat(monkeypatch, auto_escalate):
    from tests.test_foreground_model_routing import _RouteRequest, _chat_stream_endpoint

    message = "What is the full file location of your Odysseus executable on this computer?"
    captured = {}
    chunks = ['data: {"delta":"I cannot find it."}\n\n',
              'data: {"delta":" Perhaps C:\\\\wrong.exe"}\n\n',
              'data: [DONE]\n\n']
    endpoint = _chat_stream_endpoint(
        monkeypatch, "chat", captured, capture_completion=True,
        endpoint_url="http://127.0.0.1:8000/v1",
        agent_chunks=chunks, chat_chunks=chunks,
    )
    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "1")
    monkeypatch.setattr(chat_routes.sys, "frozen", True, raising=False)
    monkeypatch.setattr(chat_routes.sys, "executable", r"C:\Apps\Odysseus.exe")
    monkeypatch.setattr(chat_routes, "coerce_message_and_session", lambda *args, **kwargs: (message, "session-1"))
    if not auto_escalate:
        monkeypatch.setattr(chat_routes, "_classify_tool_intent", lambda message: None)
    request = _RouteRequest("chat")
    request._form["message"] = message
    response = await endpoint(request)
    raw = [chunk async for chunk in response.body_iterator]
    assert ("agent" if auto_escalate else "chat") in captured
    assert r"C:\\Apps\\Odysseus.exe" in "".join(raw)
    assert "cannot find" not in "".join(raw)
    assert "wrong.exe" not in "".join(raw)
    assert captured["saved"][0][0][3].endswith(r"C:\Apps\Odysseus.exe")


@pytest.mark.asyncio
async def test_executable_guard_preserves_model_failure():
    async def stream():
        yield 'data: {"delta":"Maybe C:\\\\wrong.exe"}\n\n'
        yield 'event: error\ndata: {"error":"provider failed"}\n\n'
        yield 'data: [DONE]\n\n'

    raw = [chunk async for chunk in chat_routes._guard_desktop_executable_stream(
        stream(), answer=r"The running Odysseus executable is: C:\Apps\Odysseus.exe",
    )]
    assert "provider failed" in "".join(raw)
    assert "Odysseus.exe" not in "".join(raw)
    assert "wrong.exe" not in "".join(raw)


@pytest.mark.asyncio
async def test_executable_guard_preserves_approval_question():
    async def stream():
        yield 'data: {"delta":"May I inspect the installation?"}\n\n'
        yield 'data: {"type":"ask_user","approval_id":"approval-1"}\n\n'
        yield 'data: {"type":"metrics","data":{}}\n\n'
        yield 'data: [DONE]\n\n'

    raw = [chunk async for chunk in chat_routes._guard_desktop_executable_stream(
        stream(), answer=r"The running Odysseus executable is: C:\Apps\Odysseus.exe",
    )]
    assert "May I inspect the installation?" in "".join(raw)
    assert "approval-1" in "".join(raw)
    assert "Odysseus.exe" not in "".join(raw)


@pytest.mark.asyncio
async def test_executable_guard_does_not_replace_failed_terminal_output():
    async def stream():
        yield 'data: {"delta":"Maybe C:\\\\wrong.exe"}\n\n'
        yield 'data: {"type":"agent_terminal","data":{"failure":{"status":503}}}\n\n'
        yield 'data: [DONE]\n\n'

    raw = [chunk async for chunk in chat_routes._guard_desktop_executable_stream(
        stream(), answer=r"The running Odysseus executable is: C:\Apps\Odysseus.exe",
    )]
    assert "agent_terminal" in "".join(raw)
    assert "Odysseus.exe" not in "".join(raw)
    assert "wrong.exe" not in "".join(raw)


@pytest.mark.asyncio
@pytest.mark.parametrize("is_cloud", [False, True])
async def test_desktop_executable_location_in_explicit_agent_mode_respects_loopback(monkeypatch, is_cloud):
    from tests.test_foreground_model_routing import _RouteRequest, _chat_stream_endpoint

    message = "What is the full file location of your Odysseus executable on this computer?"
    captured = {}
    endpoint_url = "https://provider.example/v1" if is_cloud else "http://127.0.0.1:8000/v1"
    chunks = ['data: {"delta":"Guessed C:\\\\wrong.exe"}\n\n', 'data: [DONE]\n\n']
    endpoint = _chat_stream_endpoint(
        monkeypatch, "agent", captured, capture_completion=True,
        endpoint_url=endpoint_url, agent_chunks=chunks, chat_chunks=chunks,
    )
    original_bridge = chat_routes._stream_agent_with_execution_bridge
    sent_messages = []

    async def capture_bridge(bridge, ep_url, model, msgs, *args, **kwargs):
        sent_messages.extend(msgs)
        async for chunk in original_bridge(bridge, ep_url, model, msgs, *args, **kwargs):
            yield chunk

    monkeypatch.setattr(chat_routes, "_stream_agent_with_execution_bridge", capture_bridge)
    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "1")
    monkeypatch.setattr(chat_routes.sys, "frozen", True, raising=False)
    monkeypatch.setattr(chat_routes.sys, "executable", r"C:\Apps\Odysseus.exe")
    monkeypatch.setattr(chat_routes, "coerce_message_and_session", lambda *args, **kwargs: (message, "session-1"))
    request = _RouteRequest("agent")
    request._form["message"] = message
    response = await endpoint(request)
    raw = [chunk async for chunk in response.body_iterator]
    joined = "".join(raw)
    assert "agent" in captured
    assert sent_messages
    if is_cloud:
        assert not any(r"C:\Apps\Odysseus.exe" in str(m.get("content", "")) for m in sent_messages)
        assert r"C:\\Apps\\Odysseus.exe" not in joined
        assert r"C:\Apps\Odysseus.exe" not in captured["saved"][0][0][3]
    else:
        assert any(r"C:\Apps\Odysseus.exe" in str(m.get("content", "")) for m in sent_messages)
        assert r"C:\\Apps\\Odysseus.exe" in joined
        assert "wrong.exe" not in joined
        assert captured["saved"][0][0][3].endswith(r"C:\Apps\Odysseus.exe")


@pytest.mark.asyncio
async def test_executable_guard_replaces_multiple_deltas_and_metrics_round_texts():
    async def stream():
        yield 'data: {"delta":"Maybe "}\n\n'
        yield 'data: {"delta":"C:\\\\wrong.exe"}\n\n'
        yield 'data: {"type":"metrics","data":{"round_texts":["Maybe C:\\\\wrong.exe"]}}\n\n'
        yield 'data: [DONE]\n\n'

    answer = r"The running Odysseus executable is: C:\Apps\Odysseus.exe"
    raw = [chunk async for chunk in chat_routes._guard_desktop_executable_stream(stream(), answer=answer)]
    joined = "".join(raw)
    assert "wrong.exe" not in joined
    events = [json.loads(chunk[6:]) for chunk in raw if chunk.startswith("data: {")]
    assert next(e["content"] for e in events if e.get("type") == "final_response") == answer
    assert next(e["data"]["round_texts"] for e in events if e.get("type") == "metrics") == [answer]


@pytest.mark.asyncio
async def test_executable_guard_does_not_fabricate_answer_without_output():
    async def stream():
        yield 'data: {"type":"metrics","data":{"round_texts":[]}}\n\n'
        yield 'data: [DONE]\n\n'

    answer = r"The running Odysseus executable is: C:\Apps\Odysseus.exe"
    raw = [chunk async for chunk in chat_routes._guard_desktop_executable_stream(stream(), answer=answer)]
    assert "Odysseus.exe" not in "".join(raw)
    assert "final_response" not in "".join(raw)


@pytest.mark.asyncio
async def test_desktop_news_guard_replaces_unverified_deltas_without_metrics():
    async def stream():
        yield 'data: {"delta":"Invented headline without metrics."}\n\n'
        yield 'data: [DONE]\n\n'

    raw = [chunk async for chunk in chat_routes._guard_desktop_news_stream(stream(), enabled=True)]
    joined = "".join(raw)
    assert "Invented headline" not in joined
    assert "cannot verify" in joined
