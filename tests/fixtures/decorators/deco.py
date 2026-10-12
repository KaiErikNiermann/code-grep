import functools


@functools.cache
@app.route(
    "/x",
    methods=["GET"],
)
# a comment between
def handler():
    return 1


class K:
    @property
    def p(self):
        return 2

    @staticmethod
    def s():
        return 3


@dataclass
class D:
    x: int = 0


@trailing_decorator_no_def
