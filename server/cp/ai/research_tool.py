from collections.abc import AsyncIterator
from logging import getLogger
from typing import Any, cast
from uuid import uuid4

import aiohttp
from apps.auth import get_user
from eve.render import send_response
from quart import Quart, Response, current_app, request
from quart.json import dumps, loads
from quart_babel import gettext as _
from superdesk import get_resource_service
from superdesk.auth.decorator import blueprint_auth
from superdesk.errors import SuperdeskApiError
from superdesk.eve_async.service import AsyncBaseService
from superdesk.flask import Blueprint
from superdesk.resource import Resource
from superdesk.text_utils import get_text
from superdesk.utc import utcnow
from superdesk.utils import get_cors_headers
from werkzeug.local import LocalProxy

from cp.archive_search import ArchiveSearchProvider

logger = getLogger(__name__)

bp = Blueprint("research_tool", __name__, url_prefix="/api")

CHAT_TITLE_MAX_LENGTH = 80
CHAT_SUMMARY_FIELDS = (
    "_id",
    "chat_id",
    "chat_title",
    "shared",
    "source_chat_id",
    "_updated",
)

CITATION_SCHEMA = {
    "citation_id": {"type": "string"},
    "uri": {"type": "string"},
    "slugline": {"type": "string"},
    "headline": {"type": "string"},
    "snippets": {
        "type": "list",
        "schema": {"type": "string"},
    },
    "date_published": {"type": "string"},
    "language": {"type": "string"},
    "source": {"type": "string"},
    "content_types": {
        "type": "list",
        "schema": {"type": "string"},
    },
}

MESSAGE_SCHEMA = {
    "type": {"type": "string", "allowed": ["QUERY", "RESPONSE"], "required": True},
    "value": {"type": "string", "required": True},
    "citations": {
        "type": "list",
        "schema": {"type": "dict", "schema": CITATION_SCHEMA},
    },
    "created": {"type": "datetime", "required": True},
}

CHAT_SCHEMA = {
    "chat_id": {"type": "string", "required": True, "unique": True},
    "chat_title": {"type": "string", "required": True},
    "user_email": {"type": "string", "readonly": True},
    "shared": {"type": "boolean", "default": False},
    "source_chat_id": {"type": "string"},
    "messages": {
        "type": "list",
        "schema": {"type": "dict", "schema": MESSAGE_SCHEMA},
    },
}


@bp.route("/research_tool/summarize", methods=["POST", "OPTIONS"])
@blueprint_auth()
async def research_tool_summarize():
    payload = await request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise SuperdeskApiError.badRequestError(_("Expected a JSON object."))

    fields: dict[str, str] = {}
    for field in ("headline", "slugline", "body_html"):
        value = payload.get(field, "")
        if not isinstance(value, str):
            raise SuperdeskApiError.badRequestError(
                _("%(field)s must be a string.", field=field)
            )
        fields[field] = value.strip()

    return await _get_research_tool_chat_response(
        query=_generate_prompt(
            headline=fields["headline"],
            slugline=fields["slugline"],
            body_html=fields["body_html"],
        ),
        chat_id=(request.args.get("chat_id") or "").strip() or None,
        user_email=_current_user_email(),
        cors_methods=["POST"],
    )


@bp.route("/research_tool/stream", methods=["GET", "OPTIONS"])
@blueprint_auth()
async def research_tool_stream():
    user_email = _current_user_email()
    chat_id = (request.args.get("chat_id") or "").strip() or None
    return await _get_research_tool_chat_response(
        query=request.args.get("q", ""),
        chat_id=chat_id,
        user_email=user_email,
        cors_methods=["GET"],
    )


async def _get_research_tool_chat_response(
    *,
    query: str,
    chat_id: str | None,
    user_email: str,
    cors_methods: list[str] | None = None,
) -> Response:
    service = get_resource_service("research_tool")
    if chat_id:
        existing = await service.find_one_async(req=None, chat_id=chat_id)
        if existing:
            _assert_chat_owner(existing, user_email)
            _assert_chat_writable(existing)

    response = Response(
        _research_tool_generator(
            service,
            {
                "query": query,
                "chat_id": chat_id,
                "user_email": user_email,
                "config": current_app.config,
                "app": cast(LocalProxy[Quart], current_app)._get_current_object(),
            },
        ),
        mimetype="text/event-stream",
    )
    response.timeout = None
    response.headers.update(
        [
            *get_cors_headers(cors_methods),
            ("Cache-Control", "no-cache"),
        ]
    )

    return response


@bp.route("/research_tool/chat", methods=["GET", "OPTIONS"])
@blueprint_auth()
async def research_tool_chat():
    user_email = _current_user_email()
    service = get_resource_service("research_tool")
    items = await service.list_user_chat_summaries(user_email)
    response_data = {"_items": items, "_meta": {"total": len(items)}}
    return await send_response(None, (response_data, utcnow(), None, 200))


@bp.route("/research_tool/chat/<chat_id>", methods=["GET", "OPTIONS"])
@blueprint_auth()
async def research_tool_chat_detail(chat_id: str):
    service = get_resource_service("research_tool")
    chat = await service.get_user_chat_detail(chat_id)
    if not chat:
        raise SuperdeskApiError.notFoundError(_("Chat not found."))
    return await send_response(None, (chat, utcnow(), None, 200))


@bp.route("/research_tool/chat/<chat_id>", methods=["PATCH"])
@blueprint_auth()
async def research_tool_chat_rename(chat_id: str):
    payload = await request.get_json(silent=True)
    if not isinstance(payload, dict) or "chat_title" not in payload:
        raise SuperdeskApiError.badRequestError(_("Missing chat_title."))

    service = get_resource_service("research_tool")
    chat = await service.rename_user_chat(chat_id, payload["chat_title"])
    if not chat:
        raise SuperdeskApiError.notFoundError(_("Chat not found."))
    return await send_response(None, (_chat_summary(chat), utcnow(), None, 200))


@bp.route("/research_tool/chat/<chat_id>/share", methods=["POST", "OPTIONS"])
@blueprint_auth()
async def research_tool_chat_share(chat_id: str):
    service = get_resource_service("research_tool")
    chat = await service.share_user_chat(chat_id)
    if not chat:
        raise SuperdeskApiError.notFoundError(_("Chat not found."))
    return await send_response(None, (_chat_summary(chat), utcnow(), None, 201))


@bp.route("/research_tool/chat/<chat_id>", methods=["DELETE", "OPTIONS"])
@blueprint_auth()
async def research_tool_chat_delete(chat_id: str):
    service = get_resource_service("research_tool")
    if not await service.delete_user_chat(chat_id):
        raise SuperdeskApiError.notFoundError(_("Chat not found."))
    return await send_response(None, (Response(status=204),))


@bp.route("/research_tool/article_lookup", methods=["GET", "OPTIONS"])
@blueprint_auth()
async def research_tool_article_lookup():
    guid = (request.args.get("guid") or "").strip()
    if not guid:
        raise SuperdeskApiError.badRequestError(_("Missing guid."))

    try:
        article = await ArchiveSearchProvider({}).fetch_async(
            guid, include_descriptions=True
        )
    except Exception:
        logger.exception("Article lookup failed guid=%s", guid)
        raise SuperdeskApiError.internalError(_("Archive search is unavailable."))

    if not article:
        raise SuperdeskApiError.notFoundError(_("Article not found."))
    return await send_response(None, (article, utcnow(), None, 200))


def _parse_sse_block(block: str) -> dict | None:
    """Parse one complete SSE event block into its JSON data payload."""
    data_parts: list[str] = []
    for line in block.split("\n"):
        if not line or line.startswith(":"):
            continue
        if line.startswith("data:"):
            data_parts.append(line[5:].lstrip())

    if not data_parts:
        return None

    try:
        return loads("\n".join(data_parts))
    except (ValueError, TypeError):
        return None


async def _research_tool_generator(service, lookup):
    """
    Proxy SSE passthrough for Agents/Runs events:
    response.created, response.starting, response.output_text.delta,
    response.output_item.added, response.output_content.full,
    response.output_item.done, response.done

    Plus CP middleware events: chat (early), response.citation (from cited_documents).
    """
    state = {
        "answer_parts": [],
        "citations": [],
        "chat_id": (lookup.get("chat_id") or "").strip(),
        "query": (lookup.get("query") or "").strip(),
        "user_email": lookup.get("user_email"),
        "app": lookup.get("app"),
        "sse_buffer": "",
    }

    async for item in service.stream_proxy_async(lookup=lookup):
        state["sse_buffer"] = (state["sse_buffer"] + item).replace("\r\n", "\n")
        while "\n\n" in state["sse_buffer"]:
            block, state["sse_buffer"] = state["sse_buffer"].split("\n\n", 1)
            block = block.strip()
            if not block:
                continue
            for extra_event in await _process_sse_block(service, state, block):
                yield extra_event
            yield f"{block}\n\n"

    remainder = state["sse_buffer"].strip()
    if remainder:
        for extra_event in await _process_sse_block(service, state, remainder):
            yield extra_event
        yield remainder


async def _save_exchange(
    service,
    app,
    *,
    chat_id: str,
    user_email: str,
    query: str,
    answer: str,
    citations: list,
) -> bool:
    """Persist a query/response exchange. Returns False on failure (already logged)."""
    try:
        async with app.app_context():
            await service.append_exchange(
                chat_id=chat_id,
                user_email=user_email,
                query=query,
                answer=answer,
                citations=citations,
            )
        return True
    except Exception:
        logger.exception(
            "Failed to save research tool exchange chat_id=%s",
            chat_id,
        )
        return False


async def _process_sse_block(service, state: dict, block: str) -> list[str]:
    """Update stream state from one SSE block; return citation events to emit."""
    events: list[str] = []
    data = _parse_sse_block(block)
    if not data:
        return events

    event_type = data.get("type")

    if event_type == "chat.id":
        chat_id = (data.get("value") or "").strip()
        if chat_id:
            state["chat_id"] = chat_id

    if event_type == "response.output_text.delta":
        delta = data.get("response", {}).get("delta", "") or ""
        state["answer_parts"].append(delta)

    elif event_type == "response.output_content.full":
        full = data.get("response", {}).get("full") or {}
        if isinstance(full, dict) and full.get("type") == "cited_documents":
            citations = [_normalize_citation(c) for c in full.get("documents", [])]
            state["citations"] = citations
            for citation_data in citations:
                events.append(
                    _sse_event(
                        "response.citation",
                        {"type": "response.citation", **citation_data},
                    )
                )

    elif event_type == "response.done":
        chat_id = state["chat_id"]
        query = state["query"]
        answer_parts = state["answer_parts"]
        app = state["app"]
        user_email = state["user_email"]
        if chat_id and query and answer_parts and app and user_email:
            saved = await _save_exchange(
                service,
                app,
                chat_id=chat_id,
                user_email=user_email,
                query=query,
                answer="".join(answer_parts),
                citations=state["citations"],
            )
            if not saved:
                events.append(
                    _sse_error(
                        value=f"Failed to save chat exchange for chat_id={chat_id}",
                        type="persist_error",
                        status="500",
                    )
                )
        state["answer_parts"] = []
        state["citations"] = []

    return events


def _sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {dumps(data)}\n\n"


def _sse_error(
    value: str,
    *,
    type: str = "error",
    status: str = "500",
) -> str:
    """Emit error events as {type, status, value}."""
    return _sse_event("error", {"type": type, "status": status, "value": value})


def _sse_chat(chat_id: str) -> str:
    return _sse_event("chat.id", {"type": "chat.id", "value": chat_id})


async def _proxy_error_event(resp: aiohttp.ClientResponse) -> str:
    body_text = await resp.text()
    logger.error(
        "Research tool proxy error status=%s body=%s",
        resp.status,
        body_text[:500],
    )
    try:
        body = loads(body_text)
        if isinstance(body, dict) and body.get("errors"):
            first = body["errors"][0] if body["errors"] else {}
            if isinstance(first, dict):
                return _sse_error(
                    value=first.get("detail") or body_text,
                    type=first.get("code") or "error",
                    status=str(first.get("status") or resp.status),
                )
    except (ValueError, TypeError):
        pass

    return _sse_error(
        value=body_text or f"Proxy request failed with status {resp.status}",
        type="error",
        status=str(resp.status),
    )


class ResearchToolResource(Resource):
    endpoint_name = "research_tool"
    schema = CHAT_SCHEMA
    query_objectid_as_string = True
    internal_resource = True
    mongo_indexes = {
        "chat_id": ([("chat_id", 1)], {"unique": True, "background": True}),
        "user_email": ([("user_email", 1)], {"background": True}),
    }


class ResearchToolService(AsyncBaseService):
    async def get_async(self, req, lookup):
        lookup = lookup or {}
        lookup["user_email"] = _current_user_email()
        lookup["shared"] = {"$ne": True}
        return await super().get_async(req, lookup)

    async def on_create_async(self, docs: list[dict]) -> None:
        for doc in docs:
            # Stream saves pass user_email explicitly (no request auth context).
            if not (doc.get("user_email") or "").strip():
                doc["user_email"] = _current_user_email()
            if not doc.get("chat_title"):
                for msg in doc.get("messages", []):
                    if msg.get("type") == "QUERY" and msg.get("value"):
                        doc["chat_title"] = _chat_title_from_query(msg["value"])
                        break
                if not doc.get("chat_title"):
                    doc["chat_title"] = _("Untitled")

    async def on_update_async(self, updates: dict, original: dict) -> None:
        # Skip when called from stream persistence (no request user); callers
        # like append_exchange already enforce ownership with the captured email.
        email = _request_user_email()
        if email:
            _assert_chat_owner(original, email)
            _assert_chat_writable(original)
        if "chat_title" in updates:
            updates["chat_title"] = _validate_chat_title(updates["chat_title"])

    async def on_delete_async(self, doc: dict) -> None:
        email = _request_user_email()
        if email:
            _assert_chat_owner(doc, email)

    async def on_fetched_item_async(self, doc: dict) -> None:
        if not _can_read_chat(doc, _current_user_email()):
            raise SuperdeskApiError.forbiddenError(
                _("Not allowed to access this chat.")
            )

    async def list_user_chat_summaries(self, user_email: str) -> list[dict]:
        cursor = await self.find_async(
            where={"user_email": user_email, "shared": {"$ne": True}}
        )
        docs = await cursor.sort("_updated", -1).to_list(length=None)
        return [_chat_summary(doc) for doc in docs]

    async def get_user_chat_detail(self, chat_id: str) -> dict | None:
        chat = await self.find_one_async(req=None, chat_id=chat_id)
        if not chat or not _can_read_chat(chat, _current_user_email()):
            return None
        return chat

    async def _find_owned_chat(self, chat_id: str) -> dict | None:
        return await self.find_one_async(
            req=None,
            chat_id=chat_id,
            user_email=_current_user_email(),
        )

    async def share_user_chat(self, chat_id: str) -> dict | None:
        chat = await self._find_owned_chat(chat_id)
        if not chat:
            return None
        if chat.get("shared"):
            raise SuperdeskApiError.badRequestError(_("Cannot share a shared copy."))
        clone = {
            "chat_id": str(uuid4()),
            "chat_title": chat.get("chat_title") or _("Untitled"),
            "user_email": chat["user_email"],
            "messages": list(chat.get("messages") or []),
            "shared": True,
            "source_chat_id": chat["chat_id"],
        }
        await self.post_async([clone])
        return clone

    async def rename_user_chat(self, chat_id: str, chat_title: Any) -> dict | None:
        chat = await self._find_owned_chat(chat_id)
        if not chat:
            return None
        updates = {"chat_title": chat_title}
        await self.patch_async(chat["_id"], updates)
        return {**chat, **updates}

    async def delete_user_chat(self, chat_id: str) -> bool:
        chat = await self._find_owned_chat(chat_id)
        if not chat:
            return False
        await self.delete_docs_async([chat])
        return True

    async def append_exchange(
        self,
        *,
        chat_id: str,
        user_email: str,
        query: str,
        answer: str,
        citations: list | None = None,
    ) -> None:
        now = utcnow()
        query_message = {"type": "QUERY", "value": query, "created": now}
        response = {
            "type": "RESPONSE",
            "value": answer,
            "citations": citations or [],
            "created": now,
        }

        doc = await self.find_one_async(req=None, chat_id=chat_id)
        if doc:
            _assert_chat_owner(doc, user_email)
            _assert_chat_writable(doc)
            await self.system_update_async(
                doc["_id"],
                {
                    "$push": {"messages": {"$each": [query_message, response]}},
                    "$set": {"_updated": now},
                },
                doc,
                change_request=True,
                push_notification=False,
            )
            return

        await self.post_async(
            [
                {
                    "chat_id": chat_id,
                    "chat_title": _chat_title_from_query(query),
                    "messages": [query_message, response],
                    "user_email": user_email,
                }
            ]
        )

    async def stream_proxy_async(self, lookup=None) -> AsyncIterator[str]:
        """Proxy SSE chunks from the research tool agent API."""
        lookup = lookup or {}
        config = lookup.get("config") or {}
        query = (lookup.get("query") or "").strip()
        if not query:
            yield _sse_error(
                value="Missing query parameter 'q'",
                type="bad_request",
                status="400",
            )
            return

        # Reuse client chat_id or create one; always return it early on the stream.
        chat_id = (lookup.get("chat_id") or "").strip() or str(uuid4())
        lookup["chat_id"] = chat_id
        yield _sse_chat(chat_id)

        url = (config.get("RESEARCH_TOOL_PROXY_URL") or "").rstrip("/")
        api_key = config.get("RESEARCH_TOOL_API_KEY") or ""
        agent_id = config.get("RESEARCH_TOOL_AGENT_ID") or ""
        timeout_seconds = config.get("RESEARCH_TOOL_TIMEOUT_SECONDS")
        if not url or not api_key or not agent_id:
            yield _sse_error(
                value=(
                    "Research tool proxy is not configured "
                    "(RESEARCH_TOOL_PROXY_URL, RESEARCH_TOOL_API_KEY, "
                    "RESEARCH_TOOL_AGENT_ID)"
                ),
                type="misconfigured",
                status="500",
            )
            return

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        body = {
            "agent": agent_id,
            "input": query,
            "stream": True,
            "thread_id": chat_id,
        }
        timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        try:
            async with (
                aiohttp.ClientSession(timeout=timeout) as session,
                session.post(url, json=body, headers=headers) as resp,
            ):
                if resp.status >= 400:
                    yield await _proxy_error_event(resp)
                    return

                async for chunk in resp.content.iter_any():
                    text = chunk.decode("utf-8", errors="replace")
                    yield text
        except aiohttp.ServerTimeoutError:
            logger.error(
                "Research tool timeout after %ss chat_id=%s",
                timeout_seconds,
                chat_id,
            )
            yield _sse_error(
                value=(
                    "Timed out waiting for research tool "
                    f"(limit {timeout_seconds} seconds)"
                ),
                type="timeout",
                status="504",
            )
        except aiohttp.ClientError as exc:
            logger.exception("Research tool proxy request failed chat_id=%s", chat_id)
            yield _sse_error(
                value=str(exc) or "Research tool proxy request failed",
                type="error",
                status="502",
            )
        except Exception:
            logger.exception(
                "Unexpected research tool proxy error chat_id=%s",
                chat_id,
            )
            yield _sse_error(
                value="Unexpected proxy error",
                type="error",
                status="500",
            )


def _normalize_citation(citation: dict) -> dict:
    """Normalize citation payloads."""
    if not citation:
        return {}

    return {
        "citation_id": citation.get("search_result_number", ""),
        "uri": citation.get("uri"),
        "slugline": citation.get("slugline"),
        "headline": citation.get("headline"),
        "snippets": citation.get("snippets"),
        "date_published": citation.get("created"),
        "language": citation.get("language"),
        "source": citation.get("infosource"),
        "content_types": citation.get("content_types"),
    }


def _request_user_email() -> str:
    return ((get_user() or {}).get("email") or "").strip()


def _current_user_email() -> str:
    email = _request_user_email()
    if not email:
        raise SuperdeskApiError.badRequestError(_("Missing user email."))
    return email


def _can_read_chat(doc: dict, email: str) -> bool:
    return doc.get("user_email") == email or bool(doc.get("shared"))


def _assert_chat_owner(doc: dict, email: str) -> None:
    if doc.get("user_email") != email:
        raise SuperdeskApiError.forbiddenError(_("Not allowed to access this chat."))


def _assert_chat_writable(doc: dict) -> None:
    if doc.get("shared"):
        raise SuperdeskApiError.forbiddenError(_("Shared copies are read-only."))


def _chat_summary(doc: dict) -> dict:
    return {key: doc[key] for key in CHAT_SUMMARY_FIELDS if key in doc}


def _validate_chat_title(title: Any) -> str:
    if not isinstance(title, str):
        raise SuperdeskApiError.badRequestError(_("chat_title must be a string."))
    title = " ".join(title.split())
    if not title:
        raise SuperdeskApiError.badRequestError(_("chat_title cannot be empty."))
    if len(title) > CHAT_TITLE_MAX_LENGTH:
        raise SuperdeskApiError.badRequestError(
            _(
                "chat_title cannot exceed %(max)s characters.",
                max=CHAT_TITLE_MAX_LENGTH,
            )
        )
    return title


def _chat_title_from_query(query: str) -> str:
    title = " ".join(query.split())
    if not title:
        return _("Untitled")
    if len(title) <= CHAT_TITLE_MAX_LENGTH:
        return title
    return title[: CHAT_TITLE_MAX_LENGTH - 1].rstrip() + "…"


def _generate_prompt(*, headline: str, slugline: str, body_html: str) -> str:
    body = get_text(body_html, "html", True).strip()
    if not body:
        raise SuperdeskApiError.badRequestError(_("Missing article body."))

    prompt_parts = [
        "Write a broadcast separate from the following article elements. Do not provide citations.",
        "Follow these broadcast style rules unless CP Style says otherwise:",
        "- One idea per sentence. Split long sentences with multiple clauses into separate sentences.",
        "- Avoid repeating the same key word twice in one sentence (e.g., don't say 'fire' twice).",
        (
            "- Don't state a number or count (e.g., 'three investigations') unless "
            "the reason is clear from context; otherwise use the general term "
            "('under investigation')."
        ),
        "- Put attribution and background in their own sentence rather than embedding it mid-sentence.",
        f"Headline: {headline}",
        f"Slugline: {slugline}",
        f"Body: {body}",
    ]
    return "\n".join(prompt_parts)


def init_app(app):
    from superdesk import blueprint, register_resource

    register_resource(
        "research_tool", ResearchToolResource, ResearchToolService, _app=app
    )
    blueprint(bp, app)
