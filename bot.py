import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties

from app import config, scheduler, web
from app.cryptopay import CryptoPay
from app.platega import Platega
from app.db import DB
from app.handlers import admin, user
from app.middlewares import ChannelGate
from app.xui import XUI


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("telezhka")

    db = await DB.open(config.DB_PATH)
    xuis = {l.key: XUI(l) for l in config.LOCATIONS}
    crypto = CryptoPay(config.CRYPTOPAY_TOKEN, config.CRYPTOPAY_TESTNET, config.CRYPTOPAY_ASSETS) \
        if config.CRYPTOPAY_TOKEN else None

    platega = Platega(config.PLATEGA_MERCHANT_ID, config.PLATEGA_SECRET, config.PLATEGA_BASE_URL,
                      config.PLATEGA_METHOD, config.PLATEGA_EMAIL) if config.PLATEGA_ON else None

    bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher(db=db, xuis=xuis, crypto=crypto, platega=platega)  # прокидываются в хендлеры по имени

    if config.REQUIRED_CHANNEL:
        gate = ChannelGate(config.REQUIRED_CHANNEL)
        user.router.message.middleware(gate)
        user.router.callback_query.middleware(gate)
    dp.include_routers(admin.router, user.router)

    runner = merger = None
    if config.WEB_PORT:
        merger = web.merger_from_config()
        extra = None
        if platega:
            from aiohttp import web as aioweb

            def extra(app):
                async def cb(request):
                    # подделку отсекаем по заголовкам, а статус всё равно перепроверяем через API
                    if not platega.check_headers(request.headers.get("X-MerchantId"),
                                                 request.headers.get("X-Secret")):
                        raise aioweb.HTTPForbidden()
                    try:
                        data = await request.json()
                        await scheduler.platega_callback(bot, db, xuis, platega, str(data.get("id", "")))
                    except Exception:
                        log.exception("platega callback")
                    return aioweb.Response(text="ok")
                app.router.add_post("/platega/callback", cb)
        runner = await web.start(config.WEB_HOST, config.WEB_PORT, merger, extra)
        log.info("склейка подписок на %s:%s", config.WEB_HOST, config.WEB_PORT)

    for l in config.LOCATIONS:
        try:
            await xuis[l.key].get_inbounds(fresh=True)
            log.info("панель %s ок", l.key)
        except Exception as e:
            log.error("панель %s недоступна: %s", l.key, e)

    task = asyncio.create_task(scheduler.run(bot, db, xuis, crypto, platega))
    log.info("%s запущен, локации: %s, крипта: %s, СБП: %s", config.BRAND,
             ", ".join(l.key for l in config.LOCATIONS), "вкл" if crypto else "выкл",
             "вкл" if platega else "выкл")
    try:
        await dp.start_polling(bot)
    finally:
        task.cancel()
        if runner:
            await runner.cleanup()
            await merger.close()
        for x in xuis.values():
            await x.close()
        if crypto:
            await crypto.close()
        if platega:
            await platega.close()
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
