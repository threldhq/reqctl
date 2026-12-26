# @req> pull_request_comment_limit@HqURHqRmn9ID 5qsg3c
LIMIT = 60000
FRAME = "**Part {at} of {count}**\n\n{said}<!-- part {at} of {count} ends -->"


def _cut(text):
    while len(said := text.encode()) > LIMIT - len(FRAME):
        room = said[:LIMIT - len(FRAME)].decode(errors="ignore")
        at = room.rfind("\n") + 1 or len(room)
        yield text[:at]
        text = text[at:]
    yield text


# @req> REQ-99974398@ynwxQzgZrn1- tbzlt3
def parts(text):
    if len(text.encode()) <= LIMIT:
        return [text]
    held = list(_cut(text))
    return [FRAME.format(at=at, count=len(held), said=said)
            for at, said in enumerate(held, 1)]
