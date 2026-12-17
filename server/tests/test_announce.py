from seneschal.core.characters import Character
from seneschal.transports.announce import SERVICE_TYPE, Announcer, local_addresses, service_info


def test_service_info_names_the_character() -> None:
    info = service_info(
        Character(id="alpha", name="Alpha", port=10700), 10701, ["192.0.2.5"], "box"
    )
    assert info.type == SERVICE_TYPE
    assert info.name == f"seneschal-alpha.{SERVICE_TYPE}"
    assert info.port == 10701
    assert info.parsed_addresses() == ["192.0.2.5"]
    assert info.properties[b"character"] == b"alpha"


def test_local_addresses_are_ipv4() -> None:
    for a in local_addresses():
        assert a.count(".") == 3


async def test_announce_and_close_on_loopback() -> None:
    ann = Announcer(["127.0.0.1"])
    await ann.announce(Character(id="alpha", name="Alpha", port=10700), 10700)
    await ann.close()
    await ann.close()
    assert ann.problem == ""
