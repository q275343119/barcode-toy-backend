from app.domain.product import Product

DIGITS = "零一二三四五六七八九"
GROUPS = ("", "万", "亿", "兆", "京")
SPEECH_LIMIT = 100
SAMPLE_RATE = 16000
CHANNELS = 1
ENCODING = "pcm_s16le"
BYTES_PER_SECOND = SAMPLE_RATE * CHANNELS * 2


def _four_digits(value: int) -> str:
    parts = []
    zero = False
    for power, unit in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        digit, value = divmod(value, power)
        if digit:
            if zero:
                parts.append("零")
            parts.append(DIGITS[digit] + unit)
            zero = False
        elif parts and value:
            zero = True
    return "".join(parts)


def _integer(value: int) -> str:
    if value == 0:
        return "零"
    result = ""
    for index, unit in reversed(list(enumerate(GROUPS))):
        group, value = divmod(value, 10000**index)
        if group:
            if result and group < 1000:
                result += "零"
            result += _four_digits(group) + unit
        elif result and value and not result.endswith("零"):
            result += "零"
    result = result.replace("零零", "零")
    return result.removeprefix("一") if result.startswith("一十") else result


def format_cny(price_minor: int) -> str:
    yuan, fraction = divmod(price_minor, 100)
    jiao, fen = divmod(fraction, 10)
    result = f"{_integer(yuan)}元" if yuan or not fraction else ""
    if jiao:
        result += f"{DIGITS[jiao]}角"
    if fen:
        result += ("零" if yuan and not jiao else "") + f"{DIGITS[fen]}分"
    return result


def speech_text(product: Product) -> str:
    if product.custom_speech_text:
        return product.custom_speech_text
    price = format_cny(product.price_minor)
    return f"{product.name[: SPEECH_LIMIT - len(price) - 1]}，{price}"
