import random
import string

from mission_control.mask import mask_text

M = "•••masked•••"


def test_known_keys():
    secrets = [
        "sk-ant-api03-" + "A" * 40,
        "ghp_" + "b" * 36,
        "AKIA" + "Q" * 16,
        "xoxb-" + "1234567890-" + "c" * 20,
        "-----BEGIN PRIVATE KEY-----\n" + "d" * 60 + "\n-----END PRIVATE KEY-----",
    ]
    for s in secrets:
        out = mask_text(f"before {s} after")
        assert out == f"before {M} after", s


def test_env_file_values():
    out = mask_text("API_KEY=abc123\nDEBUG=true", ".env.local")
    assert out == f"API_KEY={M}\nDEBUG={M}"


def test_assignments_in_code():
    assert mask_text('password = "hunter2hunter2"') == f'password = "{M}"'
    assert mask_text('{"token": "x9y8z7w6v5"}') == f'{{"token": "{M}"}}'


def _rand_b64(n):
    rng = random.Random(0)
    alphabet = string.ascii_letters + string.digits + "+/"
    return "".join(rng.choice(alphabet) for _ in range(n))


def test_high_entropy():
    assert mask_text(f"x {_rand_b64(40)} y") == f"x {M} y"
    for safe in [
        "The quick brown fox jumps over the dog",
        "123e4567-e89b-12d3-a456-426614174000",
        "9569b07a1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f",
    ]:
        assert mask_text(safe) == safe


def test_note_and_bash():
    out = mask_text("export OPENAI_API_KEY=sk-proj-" + "e" * 30)
    assert out == f"export OPENAI_API_KEY={M}"


def test_ordinary_code_untouched():
    for code in [
        "token = tokenize(x)",
        "password_hash = hash_password(pw)",
        "handleSessionTimelineScrubberChangeEventListener",
        "SUPER_LONG_CONSTANT_NAME_FOR_THE_TIMELINE_SCRUBBER",
    ]:
        assert mask_text(code) == code


def test_more_ordinary_code():
    for code in [
        "handleOAuth2SessionTimelineScrubberChangeEvent",
        "src/components/session/TimelineScrubber2/Index",
        "sorted(xs, key=len)",
        "f(token=token)",
    ]:
        assert mask_text(code) == code


def test_unquoted_secrets():
    cases = {
        "export DB_PASSWORD=hunter2abc": "hunter2abc",
        "curl -u admin:s3cretpass https://x": "s3cretpass",
        "password: hunter2abc": "hunter2abc",
        "Authorization: Bearer abcDEF123456": "abcDEF123456",
        "DATABASE_URL=postgres://u:p4ss@h/db": "p4ss",
        'password: str = "changeme"': "changeme",
    }
    for text, secret in cases.items():
        out = mask_text(text)
        assert M in out and secret not in out, text


def test_env_line_structure_preserved():
    assert mask_text("API_KEY=abc123\n\nDEBUG=true\n", ".env") == f"API_KEY={M}\n\nDEBUG={M}\n"


def test_brackets_and_numbers_kept():
    for code in [
        "client.create(max_tokens=1024)",
        "f(max_tokens=4096)",
        "call(x, retries=3)",
        "token = tokenize(x)",
        "password_hash = hash_password(pw)",
    ]:
        assert mask_text(code) == code


def test_long_numeric_secrets():
    for text, secret in {
        "DB_PASSWORD=88442219": "88442219",
        "SECRET_KEY=20251124": "20251124",
        "password=123456789": "123456789",
    }.items():
        out = mask_text(text)
        assert M in out and secret not in out, text
    for code in ["MAX_TOKENS=4096", "max_tokens=1024", "retries=3"]:
        assert mask_text(code) == code


def test_long_inputs_are_fast():
    import time

    rng = random.Random(1)
    cases = [
        ("a" * 100_000, None),
        ("".join(rng.choice("0123456789abcdef") for _ in range(100_000)), None),
        ("token" * 20_000, None),
        ("password:" + " " * 100_000 + "x", None),
        ("password: str" + " " * 100_000, None),
        ("a:" * 50_000, None),
        ("a=" * 50_000, None),
        ("1" * 100_000, None),
        ("A=x" + "\t" * 100_000 + "y", ".env"),
    ]
    for text, path in cases:
        t = time.perf_counter()
        mask_text(text, path)
        assert time.perf_counter() - t < 1, text[:20]


def test_more_key_formats():
    body = "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z"
    for s in [
        "sb_secret_" + body,
        "sk_live_" + body,
        "rk_test_" + body,
        "hf_" + body,
        "ya29." + body + "-x_y",
        "SG." + body[:22] + "." + body,
        "xapp-1-A0B1C2D3-" + body,
    ]:
        assert mask_text(f"before {s} after") == f"before {M} after", s


def test_spaced_assignment():
    key = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
    out = mask_text(f"aws_secret_access_key = {key}")
    assert out == f"aws_secret_access_key = {M}"
    assert mask_text("GITHUB_TOKEN = abc123def456") == f"GITHUB_TOKEN = {M}"
    for code in [
        "token = tokenize(x)",
        "password_hash = hash_password(pw)",
        "token = self.tokens[0]",
        "max_tokens = 128000",
        "if token == other_token2:",
        "user = admin2024",
    ]:
        assert mask_text(code) == code


def test_file_paths_with_digits_stay_readable():
    for p in ["/private/tmp/claude-501/s/713287765936/scratchpad/mc-rec/code/demo/fetch.py",
              "/Users/anaypatel/code/mission-control/.superpowers/brainstorm/76446-1798042882/content/layout.html",
              "~/code/proj-2024/src/app_v2/handlers/user123.py"]:
        assert mask_text(f"Read {p}") == f"Read {p}"
    # high-entropy secrets with slashes are still masked, including ones shaped like a path
    for s in ["/aB3xK9/Qw7Zp2LmN8vR4tY6uI1oP5sD3fG7hJ0kL2", "/q8Zx3K/r7Lm2N/p4Vw9T/s6Yb1Q/k3Hd5Jf7Gt2", ".a9F3kQ/7xLp2N/mR4tY6/uI1oP5sD3fG7hJ0kL2zz",
              "/Zr8kQ2pLw9/Xm4Tn7Bv1C/Hy6Ds3Fq0J/Wk5Gu2Ae9R"]:
        assert s not in mask_text(f"value {s} here"), s
