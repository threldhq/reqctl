# @req> pull_request_comment_limit@HqURHqRmn9ID 5qsg3c
LIMIT = 60000


def _cut(text):
    while len(said := text.encode()) > LIMIT:
        room = said[:LIMIT].decode(errors="ignore")
        at = room.rfind("\n") + 1 or len(room)
        yield text[:at]
        text = text[at:]
    yield text


# @req> REQ-99974398@ynwxQzgZrn1- tbzlt3
def parts(text):
    held = list(_cut(text))
    return [f"**Part {at} of {len(held)}**\n\n{said}<!-- part {at} of {len(held)} ends -->"
            for at, said in enumerate(held, 1)]
