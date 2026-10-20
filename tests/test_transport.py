from lightning_deploy.transport.fake import FakeTransport


def test_fake_transport_records_commands() -> None:
    transport = FakeTransport()
    transport.connect()
    result = transport.run("printf ok")
    assert result.returncode == 0
    assert transport.commands == ["printf ok"]
    transport.close()
