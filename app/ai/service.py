import logging
import re

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.models import AIKnowledgeSource
from app.ai.provider import (
    AISettings,
    ChatMessage,
    OpenAICompatibleProvider,
    RetrievedContext,
    resolve_ai_provider_config,
)
from app.catalog.models import Product
from app.catalog.service import published_products
from app.content.pages import PAGES
from app.core.config import get_settings


def retrieve_approved_context(
    db: Session,
    *,
    query: str,
    locale: str,
    limit: int = 5,
) -> RetrievedContext:
    """Deterministic initial retriever; replace with reviewed vector indexing when enabled."""
    terms = {term for term in re.findall(r"[a-zA-Z0-9]+", query.lower()) if len(term) > 2}
    rows = db.scalars(
        select(AIKnowledgeSource).where(
            AIKnowledgeSource.state == "published",
            AIKnowledgeSource.locale == locale,
        )
    ).all()
    ranked: list[tuple[int, AIKnowledgeSource]] = []
    for row in rows:
        haystack = f"{row.title} {row.content}".lower()
        score = sum(1 for term in terms if term in haystack)
        if score:
            ranked.append((score, row))
    ranked.sort(key=lambda pair: (-pair[0], pair[1].id))
    selected = [row for _, row in ranked[: max(1, min(limit, 10))]]
    return RetrievedContext(
        facts=tuple(row.content[:2000] for row in selected),
        sources=tuple(f"{row.title} · v{row.version}" for row in selected),
    )


def _format_inr(minor: int) -> str:
    return f"₹{minor / 100:,.2f}"


def _active_products_snapshot(db: Session) -> list[Product]:
    return published_products(db)[:12]


def build_website_context(
    db: Session,
    *,
    query: str,
    locale: str,
    site: dict[str, object],
) -> tuple[RetrievedContext, list[dict[str, str]], list[Product]]:
    """Gather published website facts (brand, products, knowledge base, policies)."""
    knowledge = retrieve_approved_context(db, query=query, locale=locale, limit=4)
    facts: list[str] = [
        f"Brand: {site.get('brand_name', 'Mrittika Organics')} — {site.get('tagline', '')}. {site.get('brand_description', '')}",
        "Store features: Retail checkout (COD & manual UPI when enabled), pincode shipping check, online batch lab report verification, and wholesale dealer applications.",
    ]
    sources: list[str] = list(knowledge.sources)
    facts.extend(knowledge.facts)

    products = _active_products_snapshot(db)
    for product in products:
        variants = [v for v in product.variants if v.is_active]
        price_note = (
            f"from {_format_inr(min(v.retail_price_minor for v in variants))}"
            if variants
            else "price pending"
        )
        packs = ", ".join(f"{v.label} ({_format_inr(v.retail_price_minor)})" for v in variants[:4])
        crops = product.compatible_crops or "farms and home gardens"
        facts.append(
            f"Product '{product.name}' (/products/{product.slug}, audience={product.audience}, {price_note}): "
            f"{product.short_description} Crops: {crops}. Packs: {packs or 'standard'}. "
            f"Usage: {product.application_method[:260]}"
        )

    for slug in ("quality-lab", "shipping-policy", "returns-refunds", "faq"):
        page = PAGES.get(slug)
        if page:
            facts.append(f"Page '{page.title}' (/{locale}/{slug}): {page.summary}")

    links = _suggest_links(query=query, locale=locale, products=products)
    return RetrievedContext(facts=tuple(facts), sources=tuple(sources)), links, products


def _suggest_links(*, query: str, locale: str, products: list[Product]) -> list[dict[str, str]]:
    low = query.lower()
    links: list[dict[str, str]] = []
    for product in products:
        if any(word in low for word in product.name.lower().split() if len(word) > 3):
            links.append({"label": product.name, "href": f"/{locale}/products/{product.slug}"})
    if any(w in low for w in ("batch", "lab", "report", "test", "verify", "quality", "certificate")):
        links.append({"label": "Verify Batch Report", "href": f"/{locale}/quality/verify"})
    if any(w in low for w in ("wholesale", "dealer", "bulk", "quote", "b2b")):
        links.append({"label": "Apply for Wholesale", "href": f"/{locale}/wholesale/apply"})
    if any(w in low for w in ("order", "track", "status", "bill", "invoice", "delivery", "shipping", "pincode")):
        links.append({"label": "Track Order", "href": f"/{locale}/orders/track"})
    if any(w in low for w in ("find", "recommend", "crop", "soil", "garden", "terrace", "farm", "which")):
        links.append({"label": "Product Finder", "href": f"/{locale}/product-finder"})
    if any(w in low for w in ("contact", "help", "support", "callback", "talk")):
        links.append({"label": "Contact Support", "href": f"/{locale}/contact"})
    if not links:
        links.extend(
            [
                {"label": "Browse Shop", "href": f"/{locale}/shop"},
                {"label": "Product Finder", "href": f"/{locale}/product-finder"},
                {"label": "Verify Batch", "href": f"/{locale}/quality/verify"},
            ]
        )
    deduped: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in links:
        if item["href"] not in seen:
            seen.add(item["href"])
            deduped.append(item)
    return deduped[:3]


def _offline_website_reply(
    *,
    query: str,
    locale: str,
    site: dict[str, object],
    context: RetrievedContext,
    products: list[Product],
) -> str:
    low = query.lower()
    brand = str(site.get("brand_name") or "Mrittika Organics")
    if context.facts and len(context.sources) > 0:
        # Surface matched approved knowledge directly when available.
        for fact in context.facts:
            if not fact.startswith(("Brand:", "Store features:", "Product '", "Page '")):
                return fact[:700]
    if any(w in low for w in ("batch", "lab", "report", "verify", "test", "certificate")):
        return (
            f"Every {brand} batch can be checked online on the Verify Batch page using the batch code "
            "or QR link printed on the bag. Only reviewed and published laboratory reports appear publicly."
        )
    if any(w in low for w in ("wholesale", "dealer", "bulk", "quote", "b2b")):
        return (
            "Dealers and bulk buyers can submit an application on the Wholesale page. Once approved, "
            "eligible pack wholesale rates and quote requests unlock in your wholesale account."
        )
    if any(w in low for w in ("shipping", "delivery", "pincode", "cod", "upi", "payment", "track", "order")):
        return (
            "Enter your 6-digit pincode at checkout to see delivery availability and charges. "
            "You can track any order anytime using your order number on the Track Order page."
        )
    if any(w in low for w in ("recommend", "which", "crop", "soil", "garden", "terrace", "product", "shop", "price")):
        if products:
            summary = ", ".join(
                f"{p.name} ({_format_inr(min(v.retail_price_minor for v in p.variants))})"
                if any(v.is_active for v in p.variants)
                else p.name
                for p in products[:3]
            )
            return (
                f"Currently listed products on {brand}: {summary}. "
                "Open the Shop or Product Finder to filter by crop, farm scale, or home garden."
            )
        return (
            f"Browse the {brand} Shop or use the Product Finder to match organic inputs to your crop, "
            "soil need, or balcony garden."
        )
    return (
        f"I'm {site.get('character_name', 'Bhoomi Guide')} for {brand}. Ask me about our organic products, "
        "crop recommendations, batch lab report verification, delivery/orders, or wholesale applications."
    )


async def answer_website_question(
    db: Session,
    *,
    message: str,
    history: list[ChatMessage],
    locale: str,
    site: dict[str, object],
) -> dict[str, object]:
    """Answer strictly using website data; uses configured API key when present."""
    clean_message = message.strip()[:1000]
    if not clean_message:
        raise ValueError("Please enter a question.")

    context, links, products = build_website_context(db, query=clean_message, locale=locale, site=site)
    settings = get_settings()
    api_key = settings.ai_api_key.strip()
    if api_key:
        base_url, model = resolve_ai_provider_config(
            api_key,
            base_url=settings.ai_base_url,
            model=settings.ai_model,
        )
        try:
            provider = OpenAICompatibleProvider(base_url=base_url, api_key=api_key, model=model)
            result = await provider.generate_response(
                messages=[*history[-8:], ChatMessage(role="user", content=clean_message)],
                context=context,
                settings=AISettings(max_output_chars=1200, timeout_seconds=18.0),
            )
            return {
                "reply": result.text,
                "sources": list(result.sources),
                "links": links,
                "mode": "live-ai",
            }
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            logging.getLogger(__name__).warning("Website AI provider fallback triggered: %s", exc)

    reply = _offline_website_reply(
        query=clean_message,
        locale=locale,
        site=site,
        context=context,
        products=products,
    )
    return {
        "reply": reply,
        "sources": list(context.sources),
        "links": links,
        "mode": "website-guide",
    }
