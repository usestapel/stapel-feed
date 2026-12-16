"""Post attachments are claimed, so the CDN's unclaimed-upload sweep never reaps them.

Every test drives the module's own public path (HTTP, the GDPR hook, the
user-merge handler) against the real CDN sweep a TTL plus an hour ahead
(``stapel_cdn.testing.sweep_survival``). Before 0.2.0 nothing registered
``Post.attachments``, so every attached photo was destroyed 48 h after upload.
"""
import pytest

from stapel_feed.models import ContentStatus, Post

from .helpers import V1

pytestmark = pytest.mark.django_db


def _create(client, **payload):
    r = client.post(f"{V1}/posts/", payload, format="json")
    assert r.status_code == 201, r.content
    return r.json()["id"]


def _holders(ref):
    from stapel_cdn.models import Image

    return Image.objects.get(file_hash=ref.split("/")[1]).refs


def test_the_claim_key_is_frozen():
    """Hosts that patched the defect already hold claims under this key."""
    from stapel_core.django.cdn.claims import claim_key, claim_refs

    ref = f"post/{'a' * 64}"
    post = Post(pk=41, author_id="1", body="x", attachments=[ref])
    assert claim_key(post) == ("feed", "post", "41")
    assert claim_refs(post) == {ref}
    post.status = ContentStatus.BLOCKED
    assert claim_refs(post) == {ref}, "a blocked post keeps its media"
    post.status = ContentStatus.DELETED
    assert claim_refs(post) == frozenset()


def test_post_media_survives_sweep(user, graph, client_for):
    from stapel_cdn.testing import sweep_survival
    from stapel_feed.services.posts import set_status

    client = client_for(user)
    with sweep_survival() as media:
        first, second = media.upload_image(user, kind="post"), media.upload_image(user, kind="post")
        post_id = _create(client, body="hi", attachments=[first, second])
        media.assert_survives(first)
        media.assert_survives(second)
        assert _holders(first) == [f"feed/post/{post_id}"]

        # moderation blocks and restores: the media stays
        set_status(post_id, ContentStatus.BLOCKED)
        media.assert_survives(first)
        set_status(post_id, ContentStatus.PUBLISHED)

        # the author's soft delete releases both
        assert client.delete(f"{V1}/posts/{post_id}/").status_code == 204
        media.assert_reaped(first)
        assert media.resolve(second) is None


def test_a_replaced_attachment_is_released(user, graph, client_for):
    from stapel_cdn.testing import sweep_survival

    client = client_for(user)
    with sweep_survival() as media:
        old, kept = media.upload_image(user, kind="post"), media.upload_image(user, kind="post")
        post_id = _create(client, body="hi", attachments=[old, kept])
        media.assert_survives(old)

        new = media.upload_image(user, kind="post")
        r = client.patch(f"{V1}/posts/{post_id}/", {"attachments": [new, kept]}, format="json")
        assert r.status_code == 200, r.content
        media.assert_reaped(old)
        media.assert_survives(new)
        media.assert_survives(kept)
        assert _holders(new) == [f"feed/post/{post_id}"]


def test_author_merge_keeps_the_claim(other_user, user, graph, client_for):
    from stapel_cdn.testing import sweep_survival
    from stapel_core.comm import emit

    with sweep_survival() as media:
        ref = media.upload_image(other_user, kind="post")
        post_id = _create(client_for(other_user), body="hi", attachments=[ref])
        emit("user.merged", {"from_user_id": str(other_user.pk), "into_user_id": str(user.pk)})
        media.assert_survives(ref)
        assert Post.objects.get(pk=post_id).author_id == str(user.pk)
        assert _holders(ref) == [f"feed/post/{post_id}"]


def test_gdpr_erasure_releases_the_media(user, graph, client_for):
    from stapel_cdn.testing import sweep_survival
    from stapel_feed.gdpr import erase_subject

    with sweep_survival() as media:
        ref = media.upload_image(user, kind="post")
        _create(client_for(user), body="hi", attachments=[ref])
        media.assert_survives(ref)
        assert erase_subject("account", str(user.pk))["posts"] == 1
        media.assert_reaped(ref)


def test_a_bare_queryset_update_of_attachments_is_refused(user):
    from stapel_core.django.cdn.claims import UntrackedCdnRefWrite
    from stapel_core.django.cdn.claims import update as claim_update

    from django.db import transaction

    post = Post.objects.create(author_id=str(user.pk), body="x")
    with pytest.raises(UntrackedCdnRefWrite), transaction.atomic():
        Post.objects.filter(pk=post.pk).update(attachments=[f"post/{'b' * 64}"])
    with pytest.raises(UntrackedCdnRefWrite), transaction.atomic():
        Post.objects.filter(pk=post.pk).update(status=ContentStatus.DELETED)
    assert claim_update(Post.objects.filter(pk=post.pk), attachments=[]) == 1


def test_the_migration_changes_no_column():
    """0002 only re-types the column as a ref field; the DB type is the same."""
    from importlib import import_module

    ops = import_module("stapel_feed.migrations.0002_cdn_ref_fields").Migration.operations
    assert [(type(o).__name__, o.name) for o in ops] == [("AlterField", "attachments")]
