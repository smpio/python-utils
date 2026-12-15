import base64
import zlib


def shorten_string(string: str, n: int = 50) -> str:
    assert n > 3

    if string is None:
        string = ''
    else:
        string = str(string)

    if len(string) > n:
        string = string[:n - 3] + '...'
    return string


def join_non_empty_strings(*parts, delimiter=' ') -> str:
    return delimiter.join((s for s in parts if s and isinstance(s, str)))


def compress_string(original: str) -> str:
    """Compress string for further decompression via decompress_string """
    compressed = base64.b64encode(
        zlib.compress(original.encode(), level=9)
    ).decode()
    return compressed


def decompress_string(compressed: str) -> str:
    """Decompress string previously compressed with compress_string """
    decompressed = zlib.decompress(
        base64.b64decode(compressed.encode())
    ).decode()
    return decompressed
