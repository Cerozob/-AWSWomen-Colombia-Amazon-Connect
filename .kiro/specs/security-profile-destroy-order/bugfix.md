# Bugfix Requirements Document

## Introduction

`cdk destroy` on `ConnectDemoCdkStack` fails with `DELETE_FAILED` on the Connect AI Agent Security Profile (`CfnSecurityProfile`, logical id `DemoAgentSecurityProfile5DF05010`). CloudFormation attempts to delete the security profile while the Wisdom AI agent, its published versions, and the three `associateSecurityProfiles` custom resources still reference it, so Connect refuses the deletion with a 409 `GeneralServiceException`:

> Security Profile '…' in instance '…' is in use and cannot be deleted. Associated entity IDs: [arn:aws:wisdom:…:ai-agent/…:$SAVED, …:18, …:20, …:21, …:$LATEST]

The root cause is incomplete create-order dependency wiring in `connect_demo_cdk/connect_demo_cdk/amazon_connect.py`. On destroy, CloudFormation reverses the create-order dependency graph. The security profile (`ai_agent_security_profile`) declares only `node.add_dependency(ai_agent)`. Because no dependency edge forces the published AI agent version (`publish_ai_agent_version`), the agent activation (`activate_ai_agent`), and the three `associate_agent_sp` associations to be torn down before the security profile, CloudFormation can delete the profile first, while those AI-agent entities still hold references to it. The fix is limited to adding the missing dependency edges so that on destroy the agent associations, the agent activation, and the AI agent version are removed before the security profile. No resource configuration, permissions, or API behavior changes.

## Bug Analysis

### Current Behavior (Defect)

When destroying the stack, CloudFormation deletes the security profile before the AI-agent entities that reference it, causing the deletion to fail.

1.1 WHEN `cdk destroy` runs on `ConnectDemoCdkStack` and the AI agent, its published version, its activation, and the three security-profile associations still reference the security profile THEN CloudFormation attempts to delete `CfnSecurityProfile` (`DemoAgentSecurityProfile5DF05010`) before those referencing entities are torn down

1.2 WHEN Connect receives the delete request for a security profile whose associated AI-agent entity IDs (`:$SAVED`, `:$LATEST`, and numeric versions) still exist THEN Connect rejects it with a 409 `GeneralServiceException` ("Security Profile … is in use and cannot be deleted")

1.3 WHEN the security profile deletion is rejected THEN the stack ends in `DELETE_FAILED` with `[DemoAgentSecurityProfile5DF05010]` as the failed resource, leaving stack resources orphaned

### Expected Behavior (Correct)

The destroy ordering removes every AI-agent reference to the security profile before the profile itself is deleted.

2.1 WHEN `cdk destroy` runs on `ConnectDemoCdkStack` THEN the system SHALL tear down the three `associate_agent_sp` associations, the `activate_ai_agent` activation, and the `publish_ai_agent_version` AI agent version BEFORE deleting the `CfnSecurityProfile`

2.2 WHEN Connect receives the delete request for the security profile THEN the system SHALL have already removed all AI-agent entity references so that no entity is still associated and the deletion succeeds (no 409 `GeneralServiceException`)

2.3 WHEN all resources have been processed THEN the system SHALL complete `cdk destroy` with the stack reaching `DELETE_COMPLETE` and no `DELETE_FAILED` on `DemoAgentSecurityProfile5DF05010`

### Unchanged Behavior (Regression Prevention)

The fix only adds create-order dependency edges; resource configuration and deploy behavior stay the same.

3.1 WHEN `cdk deploy` runs on a fresh or existing stack THEN the system SHALL CONTINUE TO create the AI agent, publish its version, activate it on the assistant, create the security profile, and bind the three associations successfully

3.2 WHEN the security profile is created THEN the system SHALL CONTINUE TO configure it with the same `permissions` (`Wisdom.View`), `applications` (the MCP gateway namespace and tool names), `security_profile_name`, and `instance_arn` as before

3.3 WHEN the three `associate_agent_sp` custom resources run THEN the system SHALL CONTINUE TO associate the security profile to the plain agent ARN, the `:$LATEST` ARN, and the numeric published-version ARN using the same `associateSecurityProfiles` / `disassociateSecurityProfiles` calls and `ResourceNotFoundException` ignore behavior

3.4 WHEN any resource unrelated to the security-profile/AI-agent destroy ordering is created or destroyed THEN the system SHALL CONTINUE TO behave exactly as before the fix

## Bug Condition and Properties

### Bug Condition

```pascal
FUNCTION isBugCondition(X)
  INPUT: X of type StackOperation
  OUTPUT: boolean

  // The bug is triggered on destroy, when the security profile is still
  // referenced by the AI agent version, the activation, and the associations,
  // and no dependency edge forces those to be torn down before the profile.
  RETURN X.operation = DESTROY
     AND X.securityProfileStillReferencedByAIAgentEntities = true
END FUNCTION
```

### Fix Checking

```pascal
// Property: Fix Checking - Destroy ordering removes references before the profile
FOR ALL X WHERE isBugCondition(X) DO
  result ← destroy'(X)
  ASSERT associations_deleted_before(securityProfile)
     AND activation_deleted_before(securityProfile)
     AND aiAgentVersion_deleted_before(securityProfile)
     AND result.securityProfileDeletion = SUCCESS
     AND result.stackStatus = DELETE_COMPLETE
     AND NOT result.raised_409_in_use
END FOR
```

### Preservation Checking

```pascal
// Property: Preservation Checking - all non-destroy-ordering inputs unchanged
FOR ALL X WHERE NOT isBugCondition(X) DO
  ASSERT F(X) = F'(X)
END FOR
```

Here `F` is the construct as it exists before the fix and `F'` is the construct after adding the missing dependency edges. For deploys and for every resource unrelated to the security-profile destroy ordering, `F'` produces the same synthesized template and runtime behavior as `F`.
