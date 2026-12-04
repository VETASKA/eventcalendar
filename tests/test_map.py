"""The events map: page, the per-city API behind it, city coordinates from the seed."""
from datetime import date, timedelta

from apps.catalog.models import Event, Occurrence, SitePublication
from apps.geo.models import City
from tests.conftest import harvey_item
from tests.test_public import publish_all


def soon(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def test_seed_gives_coordinates_and_keeps_manual_ones(ref):
    from django.core.management import call_command
    kyiv = City.objects.get(name="Київ")
    assert round(kyiv.lat, 1) == 50.5 and round(kyiv.lon, 1) == 30.5
    City.objects.filter(pk=kyiv.pk).update(lat=1.5, lon=2.5)
    call_command("seed_reference", stdout=open("/dev/null", "w"))
    kyiv.refresh_from_db()
    assert (kyiv.lat, kyiv.lon) == (1.5, 2.5)


def test_map_page_renders_in_three_languages(client, ref):
    r = client.get("/map/")
    html = r.content.decode()
    assert r.status_code == 200 and "leaflet" in html and "Мапа подій" in html
    assert 'href="/"' in html                      # the header links back to the calendar
    assert "Events map" in client.get("/en/map/").content.decode()
    assert "Mapa wydarzeń" in client.get("/pl/map/").content.decode()
    assert 'href="/map/"' in client.get("/").content.decode()
    assert "/map/</loc>" in client.get("/sitemap.xml").content.decode()


def test_map_api_groups_published_events_by_city(client, push, admin_user):
    push([harvey_item(1, date=soon(3)), harvey_item(2, date=soon(5)),
          harvey_item(3, date=soon(4), city="Львов"), harvey_item(4, date=soon(6)),
          harvey_item(5, date=soon(50))])
    publish_all(admin_user)
    SitePublication.objects.filter(event__intake_items__external_id="4").update(status="pending")
    d = client.get("/api/v1/map?period=month").json()
    assert [(c["name"], c["n"]) for c in d["cities"]] == [("Київ", 2), ("Львів", 1)]
    kyiv = d["cities"][0]
    assert round(kyiv["lat"], 1) == 50.5 and kyiv["url"] == f"/?city={kyiv['id']}"
    assert [e["title"] for e in kyiv["events"]] == ["Форум підприємців 1", "Форум підприємців 2"]
    ev = Event.objects.get(intake_items__external_id="1")
    assert kyiv["events"][0]["url"] == f"/events/{ev.pk}-{ev.slug}/"
    assert d["total"] == 3 and d["online"] == 0
    # a shorter period drops the later ones, a longer one adds the far one; unknown period = month
    assert client.get("/api/v1/map?period=week").json()["total"] == 3
    assert client.get("/api/v1/map?period=quarter").json()["total"] == 4
    assert client.get("/api/v1/map?period=nonsense").json()["period"] == "month"
    en = client.get("/api/v1/map?lang=en").json()["cities"][0]
    assert en["name"] == "Kyiv" and en["url"].startswith("/en/?city=")


def test_map_api_counts_an_event_once_and_skips_cancelled(client, push, admin_user):
    push([harvey_item(1, date=soon(3)), harvey_item(2, date=soon(4))])
    publish_all(admin_user)
    first, second = Event.objects.order_by("pk")
    o = first.occurrences.get()
    Occurrence.objects.create(event=first, start_date=o.start_date + timedelta(days=1),
                              end_date=o.start_date + timedelta(days=1), city=o.city)
    second.occurrences.update(status="cancelled")
    d = client.get("/api/v1/map").json()
    assert [(c["n"], len(c["events"])) for c in d["cities"]] == [(1, 1)] and d["total"] == 1


def test_map_api_filters_and_reports_online_and_unplaced_cities(client, push, admin_user):
    from apps.catalog.models import EventType
    push([harvey_item(1, date=soon(3)), harvey_item(2, date=soon(4), city="Львов"), harvey_item(3, date=soon(5))])
    publish_all(admin_user)
    one, two, three = Event.objects.order_by("pk")
    Event.objects.filter(pk=two.pk).update(event_type=EventType.objects.get(code="concert"))
    City.objects.filter(name="Львів").update(lat=None, lon=None)
    Event.objects.filter(pk=three.pk).update(format="online")
    three.occurrences.update(city=None)
    d = client.get("/api/v1/map").json()
    assert d["online"] == 1 and d["online_url"] == "/?format=online" and d["total"] == 3
    lviv = next(c for c in d["cities"] if c["name"] == "Львів")
    assert lviv["lat"] is None and lviv["n"] == 1          # listed, but the page cannot draw it
    only = client.get("/api/v1/map?type=concert").json()
    assert [c["name"] for c in only["cities"]] == ["Львів"] and only["online"] == 0
