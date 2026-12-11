"""Email deliverability analyser. DNS checks are off in the test env, so the
"unknown" path is what we exercise; the MX path is covered by test_fmcsa-style
mocks only where it matters."""
from app.services.email_verify import analyze, best_channel


def test_empty_address_is_invalid():
    a = analyze("")
    assert a.status == "invalid" and a.score == 0 and not a.reachable


def test_malformed_addresses_are_invalid():
    for bad in ["not-an-email", "a@b", "a@@b.com", "a b@c.com", "a@b..com", "@b.com", "a@.com"]:
        assert analyze(bad).status == "invalid", bad


def test_reserved_tld_is_invalid():
    for bad in ["info@deadcarrier.invalid", "x@y.test", "x@y.example", "x@y.localhost"]:
        a = analyze(bad)
        assert a.status == "invalid" and not a.reachable, bad


def test_no_dns_means_unknown_but_still_reachable():
    """A keyless install must not lose the email channel entirely."""
    a = analyze("dispatch@ironline.com")
    assert a.valid
    assert a.has_mx is None
    assert a.status == "unknown"
    assert a.reachable
    assert 0 < a.score < 60


def test_role_inbox_scores_below_named_mailbox():
    role, named = analyze("dispatch@ironline.com"), analyze("marcus@ironline.com")
    assert role.role_account and not named.role_account
    assert role.score < named.score


def test_free_provider_is_tracked():
    assert analyze("marcus.bell@gmail.com").free_provider
    assert not analyze("marcus@ironline.com").free_provider


def test_disposable_is_never_a_confident_contact():
    a = analyze("someone@mailinator.com")
    assert a.disposable
    assert a.score < 40 or a.status == "invalid"


def test_typo_domain_is_rejected():
    a = analyze("dispatch@gmial.com")
    assert a.typo_suspect == "gmail.com"
    assert a.status == "invalid"
    assert not a.reachable


def test_to_dict_has_the_fields_the_ui_reads():
    d = analyze("a@b.co").to_dict()
    for key in ("address", "domain", "status", "score", "valid", "has_mx", "issues", "flags"):
        assert key in d


def test_best_channel_picks_the_stronger_route():
    phone = analyze("dispatch@ironline.com")
    assert best_channel(80, phone)[0] == "phone"
    assert best_channel(10, phone)[0] == "email"
    assert best_channel(0, None) == (None, 0)
