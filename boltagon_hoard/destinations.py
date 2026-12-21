"""Where what is said ends up: the apps that can receive a note, chosen by voice, by hand or by an agent.

The Hub knows what each installed app accepts and makes the conversion. Here the order is understood and matched.
"""

from __future__ import annotations

import json
from pathlib import Path
from threading import Lock
from time import monotonic, sleep
from typing import Annotated, Any
from urllib.parse import quote, urlencode

from fastapi import APIRouter
from pydantic import Field

from . import APP_ID
from .hoard_link.agentkit import AppError, Tool, ann
from .hoard_link.atomic import write_json_atomic
from .hub_client import HubClient
from .rules import destination as rule
from .transcripts import TranscriptLibrary
from .transcripts_api import Model

CACHE_S = 60
MAX_STEPS = 2
FINAL = {"done", "failed", "needs_confirm", "needs_input"}


def _brief(route: dict[str, Any]) -> dict[str, Any]:
    return {"route": route["id"], "target": route["id"].rsplit(">", 1)[-1], "app": route["app"], "app_name": route.get("app_name") or route["app"],
            "to": route.get("to"), "label": route.get("to_label") or {}, "does": route.get("does") or {}, "time": route.get("time"),
            "ready": bool(route.get("ready")), "steps": len(route.get("steps") or ())}


class Destinations:
    def __init__(self, hub: HubClient, token: str, library: TranscriptLibrary, folder: Path) -> None:
        self.hub, self.token, self.library = hub, token, library
        self.choices_file = folder / "destinations.json"
        self.lock = Lock()
        self.kept: dict[str, tuple[float, list[dict[str, Any]]]] = {}

    def routes(self, uri: str | None = None) -> list[dict[str, Any]]:
        """What can be done with a text, or with a thing by its address, without the ways that ask for something first."""
        key = uri or "text"
        with self.lock:
            held = self.kept.get(key)
        if held and monotonic() - held[0] < CACHE_S:
            return held[1]
        where = {"uri": uri} if uri else {"from": "text/plain"}
        answer = self.hub.request("/api/materials/routes?" + urlencode(where, quote_via=quote), token=self.token)
        rows = [row for row in answer.get("routes") or () if len(row.get("steps") or ()) <= MAX_STEPS and row.get("id")
                and not any(ask.get("required") for ask in row.get("asks") or ())]
        with self.lock:
            self.kept[key] = (monotonic(), rows)
            for old in sorted(self.kept, key=lambda name: self.kept[name][0])[:-40]:
                del self.kept[old]
        return rows

    def _choices(self) -> dict[str, str]:
        try:
            value = json.loads(self.choices_file.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def remember(self, phrase: str, target: str) -> None:
        """The next time that the same words fit several apps, the one chosen now goes first."""
        key = " ".join(sorted(rule.words(phrase)))
        if not key:
            return
        with self.lock:
            write_json_atomic(self.choices_file, {**self._choices(), key: target})

    def resolve(self, phrase: str, routes: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        found = rule.match(phrase, routes)
        if len(found) < 2:
            return (found[0] if found else None), found
        chosen = self._choices().get(" ".join(sorted(rule.words(phrase))))
        kept = next((route for route in found if route["id"].endswith(">" + str(chosen))), None)
        return kept, found

    def find(self, text: str) -> dict[str, Any]:
        order = rule.find_order(text)
        nothing = {"found": False, "rest": text}
        if order is None or not order.phrase:
            return nothing
        route, options = self.resolve(order.phrase, self.routes())
        if not options:
            return nothing
        return {"found": True, "rest": order.rest, "said": order.said, "phrase": order.phrase, "sentence": order.sentence,
                "destination": _brief(route) if route else None, "choices": [_brief(item) for item in options[:6]]}

    def listing(self, uri: str | None, limit: int) -> dict[str, Any]:
        """One row for each thing that can be made in each app, the nearest way of each."""
        seen: dict[tuple[str, str], dict[str, Any]] = {}
        for route in self.routes(uri):
            brief = _brief(route)
            seen.setdefault((brief["app"], str(sorted(brief["label"].items()) or brief["to"])), brief)
        made = []
        if uri:
            answer = self.hub.request("/api/materials/lineage?" + urlencode({"uri": uri}, quote_via=quote), token=self.token)
            for row in answer.get("made") or ():
                result = row.get("result") or {}
                if result.get("uri") and not result.get("gone"):
                    made.append({key: result.get(key) for key in ("uri", "title", "app", "app_name", "type")} | {"stale": bool(row.get("outdated"))})
        return {"items": list(seen.values())[:limit], "total": len(seen), "made": made[:12]}

    def deliver(self, *, text: str | None = None, transcript_id: str | None = None, to: str | None = None, route: str | None = None,
                title: str | None = None, wait_s: float = 0) -> dict[str, Any]:
        if transcript_id:
            view = self.library.view(transcript_id)
            source: dict[str, Any] = {"uri": f"hoard://{APP_ID}/transcript/{transcript_id}"}
            title = title or view["title"]
        else:
            source = {"text": text}
            order = rule.find_order(text or "") if not to and not route else None
            if order:
                source, to = {"text": order.rest}, order.phrase
            if not (source["text"] or "").strip():
                raise AppError("nothing_to_send", "There is no text to send. / No hay texto que llevar.", status=422)
        routes = self.routes(source.get("uri"))
        if route:
            wanted = next((row for row in routes if row["id"] == route or row["id"].endswith(">" + route.rsplit(">", 1)[-1])), None)
            options = []
        else:
            wanted, options = self.resolve(to or "", routes)
        if wanted is None:
            code = "several_destinations" if options else "no_destination"
            raise AppError(code, "Say which one with route. / Di cuál con route." if options else
                           "No installed app receives that. / Ninguna app instalada recibe eso.", status=409 if options else 404,
                           details={"choices": [_brief(row) for row in options or routes[:12]]})
        job = self.hub.request("/api/materials/convert", {**source, "route": wanted["id"], "to": wanted.get("to"), **({"title": title} if title else {})},
                               token=self.token, timeout=30)
        until = monotonic() + wait_s
        while job.get("id") and job.get("state") not in FINAL and monotonic() < until:
            sleep(0.4)
            job = self.status(str(job["id"]))
        return {"destination": _brief(wanted), "delivery": job}

    def status(self, delivery_id: str) -> dict[str, Any]:
        return self.hub.request("/api/materials/convert?" + urlencode({"id": delivery_id}), token=self.token)


class FindArgs(Model):
    text: Annotated[str, Field(min_length=1, max_length=200_000, description="The note, with the order at its end.")]


class ChoiceArgs(Model):
    phrase: Annotated[str, Field(min_length=1, max_length=200)]
    target: Annotated[str, Field(min_length=1, max_length=200)]


class ListArgs(Model):
    transcript_id: str | None = Field(None, max_length=64, description="Destinations of a kept transcript. Without it, those of any text.")
    limit: int = Field(30, ge=1, le=80)


class DeliverArgs(Model):
    text: str | None = Field(None, min_length=1, max_length=200_000, description="Text to send. It can end with its own order.")
    transcript_id: str | None = Field(None, max_length=64, description="A kept transcript or dictation, instead of text.")
    to: str | None = Field(None, max_length=200, description="Where, in plain words: 'Kafka', 'shopping list', 'tarea'.")
    route: str | None = Field(None, max_length=600, description="A route from dictation_destinations, instead of to.")
    title: str | None = Field(None, max_length=300)
    wait_s: float = Field(20, ge=0, le=50, description="Seconds to wait for the result. The delivery goes on after that.")

    def model_post_init(self, _) -> None:
        if (self.text is None) == (self.transcript_id is None):
            raise ValueError("Send text or transcript_id")


class StatusArgs(Model):
    id: Annotated[str, Field(min_length=1, max_length=200)]


def destination_entry_points(places: Destinations) -> tuple[APIRouter, tuple[Tool, ...]]:
    router = APIRouter(prefix="/api")

    @router.post("/dictation/destination")
    def find(args: FindArgs) -> dict[str, Any]:
        try:
            return places.find(args.text)
        except AppError as error:
            # Without the Hub the words simply stay in the note.
            return {"found": False, "rest": args.text, "reason": error.code}

    @router.put("/dictation/destination")
    def remember(args: ChoiceArgs) -> dict[str, Any]:
        places.remember(args.phrase, args.target)
        return {"ok": True}

    @router.get("/destinations")
    def listing(uri: str | None = None, limit: int = 40) -> dict[str, Any]:
        return places.listing(uri, max(1, min(limit, 80)))

    def list_tool(_, args: ListArgs) -> dict[str, Any]:
        if args.transcript_id:
            places.library.view(args.transcript_id)
        return places.listing(f"hoard://{APP_ID}/transcript/{args.transcript_id}" if args.transcript_id else None, args.limit)

    return router, (
        Tool("dictation_destinations", "List the apps and things a note or a transcript can become now, and what was already made from it / "
             "Adónde se puede llevar una nota o una transcripción, y lo que ya ha salido de ella.", ListArgs, ann(read_only=True), list_tool, fit_items=True),
        Tool("dictation_destination", "Understand the order at the end of a note, such as 'apúntalo como tarea' or 'send it to Kafka': the note "
             "without it and the app it means. Sends nothing / Entender la orden final de una nota.", FindArgs, ann(read_only=True),
             lambda _, args: places.find(args.text)),
        Tool("dictation_deliver", "Take a text or a kept transcript to another app as a paper, a task, a recipe, a shopping list, a presentation… "
             "Say where in plain words, or let the text end with its own order / Llevar lo dicho a otra app.", DeliverArgs, ann(),
             lambda _, args: places.deliver(text=args.text, transcript_id=args.transcript_id, to=args.to, route=args.route, title=args.title,
                                            wait_s=args.wait_s), timeout_s=60, capped=False),
        Tool("dictation_delivery", "Follow a delivery and get the address of what it made / Seguir una entrega.", StatusArgs, ann(read_only=True),
             lambda _, args: places.status(args.id)),
    )
