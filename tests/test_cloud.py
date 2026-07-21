from openstack_orchestrator.utils import cloud


class FakeServer:
    def __init__(self, root_device_name):
        self.id = "head-1"
        self.root_device_name = root_device_name


class FakeAttachment:
    def __init__(self, device, volume_id):
        self.device = device
        self.volume_id = volume_id


class FakeVolume:
    def __init__(self, volume_image_metadata):
        self.volume_image_metadata = volume_image_metadata


class FakeCompute:
    def __init__(self, attachments):
        self._attachments = attachments

    def volume_attachments(self, server_id):
        return self._attachments


class FakeBlockStorage:
    def __init__(self, volumes_by_id):
        self._volumes = volumes_by_id

    def get_volume(self, volume_id):
        return self._volumes[volume_id]


class FakeConn:
    def __init__(self, attachments, volumes_by_id):
        self.compute = FakeCompute(attachments)
        self.block_storage = FakeBlockStorage(volumes_by_id)


def test_boot_volume_image_id_reads_cinder_metadata_for_the_root_device():
    """A boot-from-volume head has no image of its own; Cinder remembers what
    the volume was created from, regardless of the volume's size."""
    conn = FakeConn(
        attachments=[FakeAttachment("/dev/vda", "vol-root")],
        volumes_by_id={"vol-root": FakeVolume({"image_id": "img-123"})},
    )
    assert cloud.boot_volume_image_id(conn, FakeServer("/dev/vda")) == "img-123"


def test_boot_volume_image_id_ignores_attachments_that_are_not_the_root_device():
    """/data can already be attached by the time this runs; only the root disk's
    own attachment should be consulted."""
    conn = FakeConn(
        attachments=[
            FakeAttachment("/dev/vdb", "vol-data"),
            FakeAttachment("/dev/vda", "vol-root"),
        ],
        volumes_by_id={
            "vol-data": FakeVolume({"image_id": "wrong-image"}),
            "vol-root": FakeVolume({"image_id": "img-123"}),
        },
    )
    assert cloud.boot_volume_image_id(conn, FakeServer("/dev/vda")) == "img-123"


def test_boot_volume_image_id_none_without_a_root_device_name():
    conn = FakeConn(attachments=[], volumes_by_id={})
    assert cloud.boot_volume_image_id(conn, FakeServer(None)) is None


def test_boot_volume_image_id_none_when_the_volume_has_no_image_metadata():
    """The volume was not created from an image (e.g. blank), so there is
    nothing to copy for compute nodes."""
    conn = FakeConn(
        attachments=[FakeAttachment("/dev/vda", "vol-root")],
        volumes_by_id={"vol-root": FakeVolume(None)},
    )
    assert cloud.boot_volume_image_id(conn, FakeServer("/dev/vda")) is None
