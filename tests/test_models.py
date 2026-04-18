from cc_monitor.models import Session, Project, ToolStats, CompactEvent, Operation


def test_session_total_tokens():
    s = Session("sid", "/proj")
    s.total_input = 100
    s.total_output = 20
    assert s.total_tokens == 120


def test_session_compact_count():
    s = Session("sid", "/proj")
    assert s.compact_count == 0
    s.compact_events.append(CompactEvent(0, 1000, 500))
    assert s.compact_count == 1


def test_compact_event_saved():
    e = CompactEvent(0, 1000, 300)
    assert e.saved == 700


def test_project_totals():
    p = Project("myproj", "-home-user-myproj")
    s1 = Session("s1", "/proj")
    s1.total_input = 100
    s1.total_output = 10
    p.sessions["s1"] = s1

    s2 = Session("s2", "/proj")
    s2.total_input = 50
    s2.total_output = 5
    p.sessions["s2"] = s2

    assert p.total_tokens == 165
    assert p.session_count == 2
    assert p.total_cost == 0.0


def test_project_billable_tokens():
    p = Project("myproj", "-home-user-myproj")
    s = Session("s1", "/proj")
    s.total_input = 100
    s.total_output = 20
    s.cache_read = 300
    s.cache_write = 40
    p.sessions["s1"] = s
    assert p.billable_tokens == 460


def test_project_active_session():
    p = Project("myproj", "-home-user-myproj")
    s = Session("s1", "/proj")
    s.active = True
    p.sessions["s1"] = s
    assert p.active_session is s


def test_project_tool_totals():
    p = Project("myproj", "-home-user-myproj")
    s = Session("s1", "/proj")
    s.tool_stats["bash"].tokens = 1000
    s.tool_stats["bash"].cost = 0.01
    s.tool_stats["bash"].count = 2
    p.sessions["s1"] = s

    totals = p.tool_totals()
    assert totals["bash"].tokens == 1000
    assert totals["bash"].cost == 0.01
    assert totals["bash"].count == 2


def test_project_compact_saved():
    p = Project("myproj", "-home-user-myproj")
    s = Session("s1", "/proj")
    s.compact_events.append(CompactEvent(0, 2000, 500))
    p.sessions["s1"] = s
    assert p.compact_saved() == 1500
