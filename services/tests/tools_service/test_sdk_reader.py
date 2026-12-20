from tools_service.azure_clients import AzureSdkReader

SUB = "1bc9c02f-faa9-498b-a492-47830ed1dfef"


def make_reader(captured):
    r = AzureSdkReader(SUB, "ba", "bp", credential=object())

    async def fake_graph(query):
        captured.append(query)
        return []

    r._graph = fake_graph
    return r


async def test_rg_summary_query_avoids_reserved_count_column():
    captured = []
    await make_reader(captured).rg_summary("rg-aifoundry-poc")
    assert "count=" not in captured[0].replace(" ", "")
    assert "resources=count()" in captured[0].replace(" ", "")


async def test_resources_query_filters_both():
    captured = []
    await make_reader(captured).resources(type="microsoft.network/virtualnetworks", rg="rg1")
    assert "type =~ 'microsoft.network/virtualnetworks'" in captured[0]
    assert "resourceGroup =~ 'rg1'" in captured[0]


def test_cost_definition_filters_on_subscription():
    d = make_reader([])._cost_definition()
    assert d.dataset.filter.dimensions.name == "SubscriptionId"
    assert d.dataset.filter.dimensions.values_property == [SUB]
    assert d.timeframe == "MonthToDate"


def test_cost_scope_is_billing_profile():
    assert make_reader([])._cost_scope() == "/providers/Microsoft.Billing/billingAccounts/ba/billingProfiles/bp"
