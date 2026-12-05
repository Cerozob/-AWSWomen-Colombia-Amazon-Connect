# Security Profile Destroy Order Bugfix Design

## Overview

`cdk destroy` on `ConnectDemoCdkStack` fails with `DELETE_FAILED` on the Connect AI Agent Security Profile (`CfnSecurityProfile`, logical id `DemoAgentSecurityProfile5DF05010`). CloudFormation destroys resources in the reverse of the create-order dependency graph. The security profile construct (`ai_agent_security_profile`) declares only one create-order edge, `node.add_dependency(ai_agent)`. Nothing forces the published AI agent version (`publish_ai_agent_version`) or the agent activation (`activate_ai_agent`) to be created *after* the profile, so on destroy CloudFormation is free to delete the profile while those two AI-agent entities still reference it. Connect then rejects the deletion with a 409 `GeneralServiceException` ("Security Profile … is in use").

The fix adds two create-order dependency edges on `ai_agent_security_profile` so the profile is created *after* `publish_ai_agent_version` and `activate_ai_agent`, and therefore destroyed *before* them. The three `associate_agent_sp` custom resources already depend on `ai_agent_security_profile`, so they are already destroyed before the profile; they do not need new edges. The change is limited to dependency wiring in `connect_demo_cdk/connect_demo_cdk/amazon_connect.py`. No resource configuration, permissions, API calls, or synthesized resource properties change.

## Glossary

- **Bug_Condition (C)**: The stack operation is `DESTROY` and the security profile is still referenced by the AI-agent version and activation when CloudFormation tries to delete it, because no create-order edge forces those to be torn down first.
- **Property (P)**: On destroy, every AI-agent reference to the security profile (the three associations, the activation, and the published version) is removed *before* the `CfnSecurityProfile` is deleted, so the deletion succeeds and the stack reaches `DELETE_COMPLETE`.
- **Preservation**: Deploy behavior and every synthesized resource (properties, permissions, API calls) other than the added create-order edges stay identical. For any operation that is not the destroy ordering described by C, `F(X) = F'(X)`.
- **`ai_agent`** (`wisdom.CfnAIAgent`, construct id `OrchestrationAgent`, defined ~line 843 of `amazon_connect.py`): the ORCHESTRATION AI agent whose ARN the security profile binds to.
- **`publish_ai_agent_version`** (`wisdom.CfnAIAgentVersion`, construct id `DemoAgentVersion{agent_content_hash}`, ~line 1060): the published numeric agent version. Currently `node.add_dependency(ai_agent)`.
- **`activate_ai_agent`** (`cr.AwsCustomResource`, construct id `ActivateOrchestrationAgent`, ~line 1085): activates the published version on the assistant via `updateAssistantAIAgent` (delete via `removeAssistantAIAgent`). Currently depends on `ai_agent` and `publish_ai_agent_version`.
- **`ai_agent_security_profile`** (`cfn_connect.CfnSecurityProfile`, construct id `AgentSecurityProfile`, ~line 1146): the `Wisdom.View` security profile bound to the AI agent. Currently its only edge is `node.add_dependency(ai_agent)`.
- **`associate_agent_sp`** (three `cr.AwsCustomResource`, construct ids `AgentSecurityProfileAssociation`, `AgentSecurityProfileLatest`, `AgentSecurityProfileVersion{agent_content_hash}`, created in the `for sp_id, … in sp_targets` loop, ~line 1218): bind the profile to the plain agent ARN, the `:$LATEST` ARN, and the numeric-version ARN via `associateSecurityProfiles` (delete via `disassociateSecurityProfiles`). Each already depends on `ai_agent_security_profile`, `ai_agent`, `publish_ai_agent_version`, and `activate_ai_agent`.

## Bug Details

### Bug Condition

The bug manifests on `cdk destroy`. Because `ai_agent_security_profile` only depends on `ai_agent`, CloudFormation's reverse-order destroy is free to delete the `CfnSecurityProfile` while `publish_ai_agent_version` and `activate_ai_agent` still exist and still reference the profile's associated AI-agent entity IDs (`:$SAVED`, `:$LATEST`, and the numeric version). Connect refuses to delete a security profile that is still in use.

**Formal Specification:**
```
FUNCTION isBugCondition(input)
  INPUT: input of type StackOperation
  OUTPUT: boolean

  RETURN input.operation = DESTROY
         AND securityProfileStillReferencedByAIAgentEntities(input) = true
         // true today because no create-order edge forces
         // publish_ai_agent_version / activate_ai_agent to be destroyed
         // before ai_agent_security_profile
END FUNCTION
```

### Examples

- **Published version outlives the profile**: On destroy, CloudFormation deletes `DemoAgentSecurityProfile5DF05010` while `publish_ai_agent_version` (`…/ai-agent/…:18` / numeric version) still exists → Connect returns 409 `GeneralServiceException`, associated entity IDs include the numeric version. Expected: the version is deleted first, then the profile deletes cleanly.
- **Activation outlives the profile**: The `activate_ai_agent` custom resource (binding `:$LATEST` / `:$SAVED` on the assistant) has not run its `removeAssistantAIAgent` delete when the profile delete is attempted → the `:$LATEST` / `:$SAVED` references still exist → 409. Expected: the activation is removed first.
- **Associations (already correct)**: The three `associate_agent_sp` resources depend on `ai_agent_security_profile`, so on destroy they run `disassociateSecurityProfiles` before the profile is deleted. This part is not defective and must stay unchanged.
- **Edge case — fresh deploy**: On `cdk deploy`, the new edges only add ordering already implied by data references (the associations consume the version id and the activation), so deploy order and the synthesized template for every resource are unchanged.

## Expected Behavior

### Preservation Requirements

**Unchanged Behaviors:**
- `cdk deploy` continues to create the AI agent, publish its version, activate it on the assistant, create the security profile, and bind the three associations successfully, in a valid order.
- The security profile is still configured with the same `permissions` (`Wisdom.View`), `applications` (the MCP gateway namespace and `gateway.TOOL_NAMES`), `security_profile_name` (`demoagent{suffix}SP`), and `instance_arn`.
- The three `associate_agent_sp` custom resources still use the same `associateSecurityProfiles` / `disassociateSecurityProfiles` calls, the same `ResourceNotFoundException` ignore behavior, the same own-Lambda `policy=sp_policy` with `install_latest_aws_sdk=True`, and the same three entity ARNs (plain, `:$LATEST`, numeric version).
- Every resource unrelated to the security-profile / AI-agent destroy ordering is created and destroyed exactly as before.

**Scope:**
All inputs that do NOT match the bug condition must be completely unaffected. This includes:
- Any `cdk deploy` (fresh or update).
- The synthesized CloudFormation template properties of every resource (only `DependsOn` edges on the security profile change; no `Properties` change).
- Destroy of any resource other than the ordering between `ai_agent_security_profile` and `publish_ai_agent_version` / `activate_ai_agent`.

The expected *correct* behavior for buggy inputs is defined in the Correctness Properties section (Property 1).

## Hypothesized Root Cause

Based on the bug description and the source, the cause is a single gap in create-order dependency wiring:

1. **Missing create-order edges on the security profile** (primary, high confidence): `ai_agent_security_profile.node.add_dependency(ai_agent)` is the profile's only edge (~line 1162). Nothing makes the profile depend on `publish_ai_agent_version` or `activate_ai_agent`, so reverse-order destroy can delete the profile before those two referencing entities. This is the root cause the fix targets.

2. **Associations are already ordered correctly** (confirmed, no change needed): each `associate_agent_sp` calls `node.add_dependency(ai_agent_security_profile)` (plus `ai_agent`, `publish_ai_agent_version`, `activate_ai_agent`). Depending on the profile means the associations are torn down *before* the profile on destroy, which is correct. Their `disassociateSecurityProfiles` on-delete removes the association references first.

3. **Not a permissions/API issue**: `cr_role` and `sp_policy` already grant `Associate`/`DisassociateSecurityProfiles`, and the delete calls (`disassociateSecurityProfiles`, `removeAssistantAIAgent`) already exist. The failure is purely ordering, so the fix does not touch IAM or SDK calls.

## Correctness Properties

Property 1: Bug Condition - Destroy removes AI-agent references before the security profile

_For any_ input where the bug condition holds (`isBugCondition` returns true — a `DESTROY` where the profile is still referenced), the fixed construct SHALL cause CloudFormation to delete the three `associate_agent_sp` associations, the `activate_ai_agent` activation, and the `publish_ai_agent_version` AI agent version BEFORE deleting `ai_agent_security_profile` (`CfnSecurityProfile`), so the profile deletion succeeds with no 409 `GeneralServiceException` and the stack reaches `DELETE_COMPLETE`.

**Validates: Requirements 2.1, 2.2, 2.3**

Property 2: Preservation - Deploy and unrelated resources unchanged

_For any_ input where the bug condition does NOT hold (`isBugCondition` returns false — every `cdk deploy`, and the destroy of any resource unrelated to this ordering), the fixed construct SHALL produce the same result as the original construct: the same synthesized resource properties, permissions, API calls, and create/destroy behavior, differing only by the two added `DependsOn` edges on the security profile.

**Validates: Requirements 3.1, 3.2, 3.3, 3.4**

## Fix Implementation

### Changes Required

Assuming the root cause analysis is correct, the fix adds two create-order dependency edges and nothing else.

**File**: `connect_demo_cdk/connect_demo_cdk/amazon_connect.py`

**Location**: immediately after the existing `ai_agent_security_profile.node.add_dependency(ai_agent)` line (~line 1162), after `ai_agent_security_profile` is constructed and after both `publish_ai_agent_version` (~line 1060) and `activate_ai_agent` (~line 1085) are already defined.

**Specific Changes**:
1. **Add edge: profile depends on published version**: `ai_agent_security_profile.node.add_dependency(publish_ai_agent_version)` — forces the profile to be created after the version, so on destroy the version is removed first.

2. **Add edge: profile depends on activation**: `ai_agent_security_profile.node.add_dependency(activate_ai_agent)` — forces the profile to be created after the activation, so on destroy the activation's `removeAssistantAIAgent` runs first, clearing the `:$LATEST` / `:$SAVED` references.

3. **Keep the existing edge**: retain `ai_agent_security_profile.node.add_dependency(ai_agent)`. (Transitively implied by the two new edges, but kept for readability and to avoid an unrelated diff.)

4. **No change to the associations**: leave the four `associate_agent_sp.node.add_dependency(...)` calls as-is. They already order the associations before the profile on destroy.

5. **Add a brief comment** explaining the destroy-order intent (the "why"), e.g. that these edges make CloudFormation tear down the version and activation before the profile so Connect does not reject the delete with a 409.

### Acyclicity Verification

CDK rejects a construct dependency cycle at synth time, so the added edges must not close one. Model the create-order graph as directed edges `A → B` meaning "A depends on B" (A created after B, destroyed before B). Relevant nodes and edges:

Existing:
- `publish_ai_agent_version → ai_agent`
- `activate_ai_agent → ai_agent`
- `activate_ai_agent → publish_ai_agent_version`
- `ai_agent_security_profile → ai_agent`
- each `associate_agent_sp → {ai_agent_security_profile, ai_agent, publish_ai_agent_version, activate_ai_agent}`

Added:
- `ai_agent_security_profile → publish_ai_agent_version`
- `ai_agent_security_profile → activate_ai_agent`

A cycle through a new edge would require a path from `publish_ai_agent_version` or `activate_ai_agent` back to `ai_agent_security_profile`. Both of those nodes have out-edges only to `ai_agent` (and `activate_ai_agent → publish_ai_agent_version`); neither reaches `ai_agent_security_profile`, because nothing the profile points to depends on the profile. The `associate_agent_sp` resources are pure sinks — they have in-edges from nothing (no construct depends on them), so they cannot be part of any cycle. Therefore the graph remains a DAG; a valid topological order exists:

```
ai_agent → publish_ai_agent_version → activate_ai_agent
         → ai_agent_security_profile → associate_agent_sp (×3)
```

Destroy (reverse) order:

```
associate_agent_sp (×3) → ai_agent_security_profile
   → activate_ai_agent → publish_ai_agent_version → ai_agent
```

which deletes all four referencing entities before the profile, satisfying Property 1. The design confirms the result is acyclic.

## Testing Strategy

### Validation Approach

Two phases: first surface counterexamples that demonstrate the destroy-order bug on the unfixed construct (as a synth-level dependency assertion, since a live `cdk destroy` against Connect is slow and account-bound), then verify the fix orders the teardown correctly and preserves the synthesized template for everything else. Tests operate on the synthesized CloudFormation template (`aws_cdk.assertions.Template`) and on the construct dependency graph, which is where the defect and the fix live.

### Exploratory Bug Condition Checking

**Goal**: Surface counterexamples that demonstrate the bug BEFORE implementing the fix, and confirm the root cause (missing profile→version and profile→activation edges). If the counterexample does not reproduce, re-hypothesize.

**Test Plan**: Synthesize the stack and inspect the `DependsOn` of the `CfnSecurityProfile` (logical id prefix `AgentSecurityProfile` / `DemoAgentSecurityProfile`). Assert that the published-version and activation logical ids are reachable as (transitive) dependencies of the security profile. On the UNFIXED construct these edges are absent, so the assertions fail — the counterexample.

**Test Cases**:
1. **Profile depends on published version**: assert the security profile's `DependsOn` closure contains the `DemoAgentVersion…` logical id (will fail on unfixed code).
2. **Profile depends on activation**: assert the closure contains the `ActivateOrchestrationAgent` custom-resource logical id (will fail on unfixed code).
3. **Associations already before profile**: assert each `AgentSecurityProfile{Association,Latest,Version…}` depends on the security profile (passes on unfixed code — confirms this part is not the bug).
4. **Edge case — no dependency cycle**: assert `app.synth()` / `Template.from_stack(...)` succeeds with the new edges (CDK would raise on a cycle). Guards the acyclicity argument above.

**Expected Counterexamples**:
- The security profile has no create-order path to `publish_ai_agent_version` or `activate_ai_agent`.
- Consequence: reverse-order destroy may delete the profile first → Connect 409 `GeneralServiceException`.

### Fix Checking

**Goal**: Verify that for all inputs where the bug condition holds, the fixed construct orders the destroy so the references are gone before the profile is deleted.

**Pseudocode:**
```
FOR ALL input WHERE isBugCondition(input) DO
  result := synth(stack_fixed)
  ASSERT securityProfile.dependsOnClosure CONTAINS publish_ai_agent_version
     AND securityProfile.dependsOnClosure CONTAINS activate_ai_agent
     AND each associate_agent_sp.dependsOn CONTAINS securityProfile
  // reverse-order destroy ⇒ associations, activation, version deleted
  // before the security profile ⇒ no 409, stack DELETE_COMPLETE
END FOR
```

### Preservation Checking

**Goal**: Verify that for all inputs where the bug condition does NOT hold, the fixed construct produces the same synthesized template as the original, apart from the two added `DependsOn` edges on the security profile.

**Pseudocode:**
```
FOR ALL input WHERE NOT isBugCondition(input) DO
  ASSERT template(F)  == template(F')   for every resource's Properties
  ASSERT depends_on(F) == depends_on(F') for every resource EXCEPT
         the security profile, whose DependsOn gains exactly the two new edges
END FOR
```

**Testing Approach**: Property-based testing is recommended for preservation because it generates many inputs across the construct's parameter domain (`suffix`, `alias_suffix`, `countries`, `claim_phone_numbers`, `instance_alias`) and checks the invariant "synthesized template unchanged except for the two profile edges" across all of them, catching cases a single fixed example would miss. Capture the baseline from the UNFIXED synth first, then assert the fixed synth matches except for the known edge delta.

**Test Cases**:
1. **Security profile Properties unchanged**: synth before and after; assert the `CfnSecurityProfile` `Properties` (permissions, applications, name, instance_arn) are byte-identical.
2. **Association resources unchanged**: assert each `associate_agent_sp` resource's `Properties` (SDK call params, policy, ignore codes) are unchanged.
3. **Only-delta is the two edges**: assert the security profile's `DependsOn` in the fixed template equals the original plus exactly the version and activation logical ids, and that no other resource's `DependsOn` changes.
4. **Deploy order still valid**: assert synth succeeds for representative construct parameters (no cycle, template well-formed).

### Unit Tests

- Assert the fixed security profile declares a (transitive) create-order dependency on `publish_ai_agent_version` and on `activate_ai_agent`.
- Assert the three `associate_agent_sp` resources still depend on the security profile (teardown-before-profile preserved).
- Assert the `CfnSecurityProfile` `Properties` (`permissions=["Wisdom.View"]`, the single MCP `applications` entry, `security_profile_name`, `instance_arn`) are unchanged versus the pre-fix synth.

### Property-Based Tests

- Over generated construct parameters (`suffix`, `alias_suffix`, `countries`, `claim_phone_numbers`, `instance_alias`), assert the synthesized template is identical to the pre-fix baseline except for the two added `DependsOn` edges on the security profile.
- Over the same inputs, assert `Template.from_stack` succeeds (no dependency cycle) — a generated-input form of the acyclicity guard.

### Integration Tests

- Deploy the stack, then `cdk destroy`, and assert the stack reaches `DELETE_COMPLETE` with no `DELETE_FAILED` on the security profile logical id (manual / pipeline integration run against a Connect-enabled account, since this is the only check that exercises the live Connect 409 path end-to-end).
- Full deploy flow: confirm the agent, version, activation, profile, and three associations are all created successfully after the fix (deploy-path preservation).
