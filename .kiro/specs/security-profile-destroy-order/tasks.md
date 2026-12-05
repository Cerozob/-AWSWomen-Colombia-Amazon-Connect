# Implementation Plan

- [x] 1. Write bug condition exploration test
  - **Property 1: Bug Condition** - Destroy removes AI-agent references before the security profile
  - **CRITICAL**: This test MUST FAIL on unfixed code - failure confirms the bug exists
  - **DO NOT attempt to fix the test or the code when it fails**
  - **NOTE**: This test encodes the expected behavior - it will validate the fix when it passes after implementation
  - **GOAL**: Surface counterexamples showing the `CfnSecurityProfile` has no create-order path to the published version or the activation
  - **Scoped PBT Approach**: The bug is deterministic for this stack; scope the property to the concrete synthesized `ConnectDemoCdkStack` template (one input case)
  - In `tests/unit/test_connect_demo_cdk_stack.py`, synthesize the stack and locate the `CfnSecurityProfile` logical id (prefix `DemoAgentSecurityProfile` / construct id `AgentSecurityProfile`)
  - Compute the transitive `DependsOn` closure of that logical id and assert it contains the `DemoAgentVersion…` published-version logical id AND the `ActivateOrchestrationAgent` activation custom-resource logical id (from Bug Condition / Fix Checking in design)
  - Run test on UNFIXED code
  - **EXPECTED OUTCOME**: Test FAILS - the two logical ids are absent from the profile's `DependsOn` closure (this is correct - it proves the bug exists)
  - Document the counterexample: the security profile's only create-order edge is to `ai_agent`, so reverse-order destroy can delete it while the version/activation still reference it (409 `GeneralServiceException`)
  - Mark task complete when the test is written, run, and the failure is documented
  - _Requirements: 1.1, 1.2, 1.3_

- [x] 2. Write preservation property tests (BEFORE implementing fix)
  - **Property 2: Preservation** - Deploy and unrelated resources unchanged
  - **IMPORTANT**: Follow observation-first methodology - capture the baseline from the UNFIXED synth first
  - Observe on UNFIXED code: the `CfnSecurityProfile` `Properties` (`permissions=["Wisdom.View"]`, the single MCP `applications` entry, `security_profile_name`, `instance_arn`) and record them
  - Observe on UNFIXED code: the three `associate_agent_sp` custom resources (`AgentSecurityProfileAssociation`, `AgentSecurityProfileLatest`, `AgentSecurityProfileVersion…`) each already have the security profile logical id in their `DependsOn`
  - Write assertions capturing the observed baseline (from Preservation Requirements in design): the security profile `Properties` are unchanged, and each `associate_agent_sp` still depends on the security profile
  - Run tests on UNFIXED code
  - **EXPECTED OUTCOME**: Tests PASS (confirms baseline behavior to preserve)
  - Mark task complete when tests are written, run, and passing on unfixed code
  - _Requirements: 3.1, 3.2, 3.3, 3.4_

- [x] 3. Fix the security-profile destroy ordering

  - [x] 3.1 Add the two create-order dependency edges
    - In `connect_demo_cdk/connect_demo_cdk/amazon_connect.py`, immediately after the existing `ai_agent_security_profile.node.add_dependency(ai_agent)` line (~line 1162), add:
      - `ai_agent_security_profile.node.add_dependency(publish_ai_agent_version)`
      - `ai_agent_security_profile.node.add_dependency(activate_ai_agent)`
    - Keep the existing `ai_agent_security_profile.node.add_dependency(ai_agent)` edge
    - Add a brief comment explaining the why: these edges make CloudFormation tear down the published version and the activation before the profile on destroy, so Connect does not reject the delete with a 409
    - Do not change the `associate_agent_sp` edges or any resource properties/permissions/API calls
    - _Bug_Condition: isBugCondition(X) where X.operation = DESTROY and securityProfileStillReferencedByAIAgentEntities = true_
    - _Expected_Behavior: expectedBehavior - associations, activation, and version deleted before the CfnSecurityProfile; deletion succeeds; stack reaches DELETE_COMPLETE_
    - _Preservation: Preservation Requirements from design - only the two DependsOn edges change; all Properties/permissions/API calls unchanged_
    - _Requirements: 2.1, 2.2, 2.3_

  - [x] 3.2 Verify bug condition exploration test now passes
    - **Property 1: Expected Behavior** - Destroy removes AI-agent references before the security profile
    - **IMPORTANT**: Re-run the SAME test from task 1 - do NOT write a new test
    - **EXPECTED OUTCOME**: Test PASSES - the profile's `DependsOn` closure now contains the `DemoAgentVersion…` and `ActivateOrchestrationAgent` logical ids (confirms bug is fixed)
    - _Requirements: 2.1, 2.2, 2.3_

  - [x] 3.3 Verify preservation tests still pass
    - **Property 2: Preservation** - Deploy and unrelated resources unchanged
    - **IMPORTANT**: Re-run the SAME tests from task 2 - do NOT write new tests
    - **EXPECTED OUTCOME**: Tests PASS - security profile `Properties` unchanged and each `associate_agent_sp` still depends on the profile (no regressions)
    - _Requirements: 3.1, 3.2, 3.3, 3.4_

- [x] 4. Verify synthesis and template DependsOn
  - Run `cdk synth` and confirm it succeeds (no dependency cycle - guards the acyclicity argument in design)
  - Inspect the synthesized `ConnectDemoCdkStack` template and confirm the `AgentSecurityProfile` (`DemoAgentSecurityProfile…`) `DependsOn` now includes the AI agent version (`DemoAgentVersion…`) and activation (`ActivateOrchestrationAgent`) custom-resource logical ids, so the reverse destroy order removes those references before the profile
  - _Requirements: 2.1, 2.2, 2.3_

- [x] 5. Run the existing unit test suite
  - Run `tests/unit/test_connect_demo_cdk_stack.py` (narrowest relevant run) and confirm it passes with no regression
  - _Requirements: 3.1, 3.2, 3.3, 3.4_

- [~] 6. Manual integration check (user runs against live AWS)
  - **NOTE**: This step touches real AWS resources and the live Connect 409 path; the user runs it manually, not the agent
  - Run `cdk deploy`, then `cdk destroy`, and confirm the stack reaches `DELETE_COMPLETE` with no `DELETE_FAILED` on `DemoAgentSecurityProfile5DF05010`
  - _Requirements: 2.2, 2.3_

- [~] 7. Checkpoint - Ensure all tests pass
  - Ensure the exploration test (now passing), preservation tests, and the existing unit suite all pass, and `cdk synth` succeeds; ask the user if questions arise
