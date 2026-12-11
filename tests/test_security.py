import pickle

import pytest

from multiai.security import Secret, mask_secret, redact


def test_mask_secret_shows_only_last_four():
    assert mask_secret("sk-ant-api03-abcdefghijklmnop") == "****mnop"


def test_mask_short_secret_fully():
    assert mask_secret("abc123") == "****"
    assert mask_secret("") == "(none)"
    assert mask_secret(None) == "(none)"


def test_secret_never_renders_value():
    s = Secret("sk-ant-api03-supersecretvalue1234")
    for rendered in (str(s), repr(s), f"{s}", format(s, ""), f"{s!r}", "%s" % (s,)):  # noqa: UP031
        assert "supersecret" not in rendered
        assert "1234" in rendered  # fingerprint only
    assert s.reveal() == "sk-ant-api03-supersecretvalue1234"


def test_secret_cannot_be_pickled():
    with pytest.raises(TypeError):
        pickle.dumps(Secret("x" * 30))


def test_secret_type_check():
    with pytest.raises(TypeError):
        Secret(123)  # type: ignore[arg-type]


def test_read_secret_strips_powershell_bom_and_rejects_control_chars():
    import io

    from multiai.auth.authentication import SecretSource, read_secret
    from multiai.errors import CredentialError

    s = read_secret(SecretSource.STDIN, stdin=io.StringIO("﻿sk-ant-api03-abc\r\n"))
    assert s.reveal() == "sk-ant-api03-abc"
    with pytest.raises(CredentialError, match="invisible"):
        read_secret(SecretSource.STDIN, stdin=io.StringIO("sk-ant-\x00abc\n"))
    with pytest.raises(CredentialError, match="whitespace"):
        read_secret(SecretSource.STDIN, stdin=io.StringIO("sk-ant abc\n"))


def test_redact_known_patterns_and_explicit_secrets():
    text = (
        "bad key sk-ant-api03-AAAAAAAAAAAAAAAA and AIzaSyA1234567890abcdefghijklmn "
        "and token ya29.a0AfH6SMBxxxxxxxxxxxxx and custom-secret-value-xyz"
    )
    out = redact(text, ["custom-secret-value-xyz"])
    assert "AAAAAAAAAAAAAAAA" not in out
    assert "AIzaSyA1234567890" not in out
    assert "a0AfH6SMB" not in out
    assert "custom-secret-value" not in out
