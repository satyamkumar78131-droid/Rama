
import asyncio
from uuid import uuid4
from datetime import datetime, timezone
from urllib.parse import quote_plus

from playwright.async_api import async_playwright

TASKS = {}


def timestamp():
    return datetime.now(timezone.utc).isoformat()


async def web_research(query):
    results = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--no-sandbox"]
        )

        try:
            page = await browser.new_page()
            url = (
                "https://html.duckduckgo.com/html/?q="
                + quote_plus(query)
            )

            await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=30000
            )

            items = page.locator(".result")
            count = min(await items.count(), 5)

            for i in range(count):
                item = items.nth(i)
                link = item.locator("a.result__a")

                title = await link.inner_text()
                href = await link.get_attribute("href")

                if title and href:
                    results.append({
                        "title": title,
                        "url": href
                    })

        finally:
            await browser.close()

    return results


async def run_task(task_id, instruction):
    TASKS[task_id]["status"] = "running"

    try:
        results = await web_research(instruction)

        TASKS[task_id]["result"] = results
        TASKS[task_id]["status"] = "completed"

    except Exception as error:
        TASKS[task_id]["status"] = "failed"
        TASKS[task_id]["error"] = str(error)[:500]

    TASKS[task_id]["completed_at"] = timestamp()


async def create_task(instruction):
    task_id = str(uuid4())

    TASKS[task_id] = {
        "id": task_id,
        "instruction": instruction,
        "status": "queued",
        "created_at": timestamp(),
        "result": None,
        "error": None
    }

    asyncio.create_task(run_task(task_id, instruction))

    return TASKS[task_id]


def get_task(task_id):
    return TASKS.get(task_id)
