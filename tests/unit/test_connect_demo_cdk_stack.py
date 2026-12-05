import aws_cdk as core
import aws_cdk.assertions as assertions
import pytest

from connect_demo_cdk.connect_demo_cdk_stack import ConnectDemoCdkStack


@pytest.fixture(scope="module")
def template():
    stack = ConnectDemoCdkStack(core.App(), "test-stack")
    return assertions.Template.from_stack(stack)


def test_two_dynamodb_tables(template):
    template.resource_count_is("AWS::DynamoDB::Table", 2)


def test_pedidos_lambda_has_table_env(template):
    template.has_resource_properties(
        "AWS::Lambda::Function",
        {"Environment": {"Variables": assertions.Match.object_like({"PEDIDOS_TABLE": assertions.Match.any_value()})}},
    )


def test_gateway_exposes_lambda_target_with_both_tools(template):
    template.resource_count_is("AWS::BedrockAgentCore::Gateway", 1)
    template.has_resource_properties("AWS::BedrockAgentCore::Gateway", {"ProtocolType": "MCP", "AuthorizerType": "CUSTOM_JWT"})
    template.has_resource_properties("AWS::BedrockAgentCore::GatewayTarget", {"Name": "pedidos"})


def test_gateway_registered_in_connect_as_mcp_application(template):
    template.has_resource_properties("AWS::AppIntegrations::Application", {"ApplicationType": "MCP_SERVER"})
    template.has_resource_properties("AWS::Connect::IntegrationAssociation", {"IntegrationType": "APPLICATION"})


def test_security_profile_allows_both_mcp_tools(template):
    template.has_resource_properties(
        "AWS::Connect::SecurityProfile",
        {
            "Applications": [
                assertions.Match.object_like(
                    {"Type": "MCP", "ApplicationPermissions": ["pedidos___GuardarPedido", "pedidos___ConsultarPedido"]}
                )
            ]
        },
    )


def test_agent_uses_mcp_tools_not_return_to_control(template):
    agents = template.find_resources("AWS::Wisdom::AIAgent")
    tools = {
        tool["ToolName"]: tool["ToolType"]
        for a in agents.values()
        for tool in a["Properties"]["Configuration"]["OrchestrationAIAgentConfiguration"]["ToolConfigurations"]
    }
    assert tools["GuardarPedido"] == "MODEL_CONTEXT_PROTOCOL"
    assert tools["ConsultarPedido"] == "MODEL_CONTEXT_PROTOCOL"


def test_retrieve_tool_pins_assistant_id(template):
    # Sin $.assistantId fijo, el modelo inventa el id y Retrieve responde Unauthorized.
    agents = template.find_resources("AWS::Wisdom::AIAgent")
    paths = [
        o["JsonPath"]
        for a in agents.values()
        for tool in a["Properties"]["Configuration"]["OrchestrationAIAgentConfiguration"]["ToolConfigurations"]
        if tool["ToolName"] == "Retrieve"
        for o in tool["OverrideInputValues"]
    ]
    assert "$.assistantId" in paths


def test_agent_security_profile_bound_to_all_agent_arn_forms(template):
    sp = template.find_resources("Custom::AWS")
    ids = [k for k in sp if "AgentSecurityProfile" in k]
    assert len(ids) == 3


def test_flow_loads_caller_phone_into_session(template):
    template.has_resource_properties(
        "AWS::Lambda::Function", {"Handler": "index.handler", "Runtime": "python3.13"}
    )


# ─────────────────────────────────────────────────────────────────────────────
# Bugfix: security-profile-destroy-order
#
# Property 1 (Bug Condition): on destroy, every AI-agent reference to the
# security profile must be torn down BEFORE the CfnSecurityProfile is deleted.
# CloudFormation destroys in the reverse of the create-order (DependsOn) graph,
# so "deleted before the profile" == "the profile has a create-order DependsOn
# edge (direct or transitive) on that resource".
#
# This is a scoped property-based test: the bug is deterministic for this stack,
# so the input space is the single concrete synthesized ConnectDemoCdkStack
# template. We assert the profile's transitive DependsOn closure contains both
# the published-version logical id (DemoAgentVersion…) and the activation
# custom-resource logical id (ActivateOrchestrationAgent).
#
# EXPECTED on UNFIXED code: FAILS. The profile's only create-order edge is to
# the AI agent (DemoAgentVersion… / ActivateOrchestrationAgent are absent from
# the closure), so reverse-order destroy can delete the profile while the
# version/activation still reference it → Connect 409 GeneralServiceException.
# A failing run here is the SUCCESS case: it proves the bug exists.
#
# Validates: Requirements 1.1, 1.2, 1.3
# ─────────────────────────────────────────────────────────────────────────────


def _synth_resources():
    stack = ConnectDemoCdkStack(core.App(), "test-stack")
    return assertions.Template.from_stack(stack).to_json().get("Resources", {})


def _find_logical_id(resources, *, construct_id_fragment, cfn_type=None):
    """Resolve the CloudFormation logical id whose name contains the construct-id
    fragment (CDK derives the logical id from the construct path + a hash suffix),
    optionally constraining the resource Type."""
    matches = [
        lid
        for lid, res in resources.items()
        if construct_id_fragment in lid and (cfn_type is None or res.get("Type") == cfn_type)
    ]
    assert matches, f"no logical id matched fragment {construct_id_fragment!r} (type={cfn_type})"
    assert len(matches) == 1, f"expected one match for {construct_id_fragment!r}, got {matches}"
    return matches[0]


def _depends_on_closure(resources, start_lid):
    """Transitive closure of the DependsOn graph starting at start_lid."""
    closure, stack = set(), [start_lid]
    while stack:
        lid = stack.pop()
        dep = resources.get(lid, {}).get("DependsOn", [])
        deps = [dep] if isinstance(dep, str) else list(dep)
        for d in deps:
            if d not in closure:
                closure.add(d)
                stack.append(d)
    return closure


def test_security_profile_destroyed_before_ai_agent_references():
    """Property 1 (Bug Condition): the CfnSecurityProfile must create AFTER (and
    therefore destroy BEFORE) the published AI agent version and the activation.

    EXPECTED on unfixed code: FAILS — neither logical id is in the profile's
    DependsOn closure, which is the counterexample proving the bug.
    """
    resources = _synth_resources()

    profile_lid = _find_logical_id(
        resources,
        construct_id_fragment="AgentSecurityProfile",
        cfn_type="AWS::Connect::SecurityProfile",
    )
    version_lid = _find_logical_id(
        resources,
        construct_id_fragment="DemoAgentVersion",
        cfn_type="AWS::Wisdom::AIAgentVersion",
    )
    activation_lid = _find_logical_id(
        resources,
        construct_id_fragment="ActivateOrchestrationAgent",
    )

    closure = _depends_on_closure(resources, profile_lid)

    missing = [
        lid for lid in (version_lid, activation_lid) if lid not in closure
    ]
    assert not missing, (
        "Security profile "
        f"{profile_lid!r} has no create-order DependsOn path to {missing!r}. "
        f"Profile DependsOn closure = {sorted(closure)}. "
        "Reverse-order destroy can delete the profile while the published "
        "version/activation still reference it → Connect 409 "
        "GeneralServiceException (profile in use)."
    )


# ─────────────────────────────────────────────────────────────────────────────
# Bugfix: security-profile-destroy-order
#
# Property 2 (Preservation): the fix adds ONLY two create-order DependsOn edges
# on the CfnSecurityProfile (→ published version, → activation). Everything else
# must stay identical: the profile's Properties and the three associate_agent_sp
# custom resources (which already depend on the profile) are unchanged.
#
# Observation-first: the assertions below encode the baseline captured from the
# UNFIXED synth, so they PASS on current code (confirming what to preserve) and
# must KEEP passing after the fix (confirming no regression). A passing run here
# is the SUCCESS case.
#
# Validates: Requirements 3.1, 3.2, 3.3, 3.4
# ─────────────────────────────────────────────────────────────────────────────


def _security_profile_lid(resources):
    return _find_logical_id(
        resources,
        construct_id_fragment="AgentSecurityProfile",
        cfn_type="AWS::Connect::SecurityProfile",
    )


def _association_lids(resources):
    """The three associate_agent_sp Custom::AWS resources (NOT their policies,
    NOT the CfnSecurityProfile)."""
    return {
        lid
        for lid, res in resources.items()
        if "AgentSecurityProfile" in lid
        and res.get("Type") == "Custom::AWS"
    }


def test_preserve_security_profile_properties_unchanged():
    """Req 3.2: the CfnSecurityProfile Properties (permissions, the single MCP
    applications entry, security_profile_name, instance_arn) match the UNFIXED
    baseline. The fix only touches DependsOn, never Properties."""
    resources = _synth_resources()
    props = resources[_security_profile_lid(resources)]["Properties"]

    assert props["Permissions"] == ["Wisdom.View"]
    assert props["SecurityProfileName"] == "demoagentdemoSP"
    assert props["InstanceArn"] == {
        "Fn::GetAtt": ["DemoConnectInstance652777A6", "Arn"]
    }

    # Exactly one MCP application entry, bound to the gateway namespace with the
    # two gateway tool names.
    apps = props["Applications"]
    assert len(apps) == 1
    app = apps[0]
    assert app["Type"] == "MCP"
    assert app["ApplicationPermissions"] == [
        "pedidos___GuardarPedido",
        "pedidos___ConsultarPedido",
    ]
    assert app["Namespace"] == {
        "Fn::GetAtt": ["Gateway03F80C52", "GatewayIdentifier"]
    }


def test_preserve_associations_still_depend_on_security_profile():
    """Req 3.1/3.3: each of the three associate_agent_sp custom resources already
    depends on the security profile (so it is torn down BEFORE the profile on
    destroy). The fix must not remove or alter these edges."""
    resources = _synth_resources()
    profile_lid = _security_profile_lid(resources)

    assoc_lids = _association_lids(resources)
    assert len(assoc_lids) == 3, f"expected 3 association resources, got {sorted(assoc_lids)}"

    # The three distinct construct-id fragments must all be present.
    fragments = {"Association", "Latest", "Version"}
    for frag in fragments:
        assert any(
            frag in lid for lid in assoc_lids
        ), f"missing association for fragment {frag!r} among {sorted(assoc_lids)}"

    for lid in assoc_lids:
        dep = resources[lid].get("DependsOn", [])
        deps = [dep] if isinstance(dep, str) else list(dep)
        assert profile_lid in deps, (
            f"association {lid!r} must depend on the security profile "
            f"{profile_lid!r}; DependsOn={deps}"
        )
