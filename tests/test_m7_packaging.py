"""M7 packaging and fake-transport regression checks."""

from io import BytesIO

from lightning_deploy.transport.base import CommandResult
from lightning_deploy.transport.fake import FakeTransport


def test_m7_fake_transport_preserves_binary_uploads_and_failures() -> None:
    command = "cat > /tmp/payload"
    transport = FakeTransport({command: CommandResult(7, "", "write failed")})
    transport.connect()

    result = transport.upload_stream(BytesIO(b"\x00\xffpayload"), command)

    assert result.returncode == 7
    assert result.stderr == "write failed"
    assert transport.uploads == [(b"\x00\xffpayload", command)]


def test_m7_fake_transport_requires_connection() -> None:
    transport = FakeTransport()

    try:
        transport.run("true")
    except RuntimeError as exc:
        assert "not connected" in str(exc)
    else:
        raise AssertionError("FakeTransport must reject commands before connect")
