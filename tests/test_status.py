from openstack_orchestrator.status import report


class FakeServer:
    def __init__(self, id, name, status):
        self.id = id
        self.name = name
        self.status = status


class Flavor:
    def __init__(self, original_name=None, name=None):
        self.original_name = original_name
        self.name = name


class FullServer:
    def __init__(self, addresses, flavor):
        self.addresses = addresses
        self.flavor = flavor


class FakeCompute:
    def __init__(self, full_by_id):
        self._full_by_id = full_by_id

    def get_server(self, server_id):
        return self._full_by_id[server_id]


class FakeConn:
    def __init__(self, full_by_id):
        self.compute = FakeCompute(full_by_id)


FACTS = {"network": "net"}


def test_node_rows_prefers_the_flavor_original_name(monkeypatch):
    """A resized flavor keeps its original_name; that is what `cluster up`
    measured against, so status should report the same name."""
    node = FakeServer("id-1", "cp-compute-1", "ACTIVE")
    full = FullServer(
        addresses={"net": [{"OS-EXT-IPS:type": "fixed", "addr": "10.0.0.5"}]},
        flavor=Flavor(original_name="m1.large", name="m1.large.resized"),
    )
    conn = FakeConn({"id-1": full})
    monkeypatch.setattr(report, "existing_nodes", lambda conn, cn: [node])

    rows = report.node_rows(conn, FACTS, "cp")

    assert rows == [("cp-compute-1", "ACTIVE", "10.0.0.5", "m1.large")]


def test_node_rows_falls_back_to_flavor_name_then_unknown(monkeypatch):
    node = FakeServer("id-1", "cp-compute-1", "ACTIVE")
    full = FullServer(addresses={}, flavor=Flavor(original_name=None, name=None))
    conn = FakeConn({"id-1": full})
    monkeypatch.setattr(report, "existing_nodes", lambda conn, cn: [node])

    rows = report.node_rows(conn, FACTS, "cp")

    assert rows == [("cp-compute-1", "ACTIVE", "-", "?")]


def test_node_rows_uses_flavor_name_when_no_original_name(monkeypatch):
    node = FakeServer("id-1", "cp-compute-1", "ACTIVE")
    full = FullServer(addresses={}, flavor=Flavor(original_name=None, name="m1.large"))
    conn = FakeConn({"id-1": full})
    monkeypatch.setattr(report, "existing_nodes", lambda conn, cn: [node])

    rows = report.node_rows(conn, FACTS, "cp")

    assert rows[0][3] == "m1.large"


def test_node_rows_covers_every_node(monkeypatch):
    a = FakeServer("id-1", "cp-compute-1", "ACTIVE")
    b = FakeServer("id-2", "cp-compute-2", "DOWN")
    full = FullServer(addresses={}, flavor=Flavor())
    conn = FakeConn({"id-1": full, "id-2": full})
    monkeypatch.setattr(report, "existing_nodes", lambda conn, cn: [a, b])

    rows = report.node_rows(conn, FACTS, "cp")

    assert [r[0] for r in rows] == ["cp-compute-1", "cp-compute-2"]
    assert [r[1] for r in rows] == ["ACTIVE", "DOWN"]
