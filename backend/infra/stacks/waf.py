"""WAF for CloudFront (design section 7, edge row). CLOUDFRONT-scoped web ACLs must live in us-east-1."""
from __future__ import annotations

import aws_cdk as cdk
from aws_cdk import aws_wafv2 as waf
from constructs import Construct


def _vis(name: str) -> waf.CfnWebACL.VisibilityConfigProperty:
    return waf.CfnWebACL.VisibilityConfigProperty(cloud_watch_metrics_enabled=True, metric_name=name, sampled_requests_enabled=True)


def _managed(name: str, priority: int, count: tuple[str, ...] = ()) -> waf.CfnWebACL.RuleProperty:
    """`count`: rules of the group only counted here (another rule below does their job with an exception)."""
    overrides = [waf.CfnWebACL.RuleActionOverrideProperty(name=r, action_to_use=waf.CfnWebACL.RuleActionProperty(count={}))
                 for r in count] or None
    return waf.CfnWebACL.RuleProperty(
        name=name, priority=priority, override_action=waf.CfnWebACL.OverrideActionProperty(none={}), visibility_config=_vis(name),
        statement=waf.CfnWebACL.StatementProperty(
            managed_rule_group_statement=waf.CfnWebACL.ManagedRuleGroupStatementProperty(vendor_name="AWS", name=name,
                                                                                         rule_action_overrides=overrides)))


MEAL_PHOTO_PATH = "/api/meals/photo"   # a meal photo (~100 KB, read in memory, never kept; the API caps it at ~300 KB)


def _body_limit(priority: int) -> waf.CfnWebACL.RuleProperty:
    """The common rule set's 8 KB body limit (SizeRestrictions_BODY), for every path but the meal photo."""
    big = waf.CfnWebACL.StatementProperty(size_constraint_statement=waf.CfnWebACL.SizeConstraintStatementProperty(
        field_to_match=waf.CfnWebACL.FieldToMatchProperty(body=waf.CfnWebACL.BodyProperty(oversize_handling="MATCH")),
        comparison_operator="GT", size=8192, text_transformations=[waf.CfnWebACL.TextTransformationProperty(priority=0, type="NONE")]))
    photo = waf.CfnWebACL.StatementProperty(byte_match_statement=waf.CfnWebACL.ByteMatchStatementProperty(
        field_to_match=waf.CfnWebACL.FieldToMatchProperty(uri_path={}), positional_constraint="EXACTLY", search_string=MEAL_PHOTO_PATH,
        text_transformations=[waf.CfnWebACL.TextTransformationProperty(priority=0, type="NONE")]))
    return waf.CfnWebACL.RuleProperty(
        name="BodySizeExceptMealPhoto", priority=priority, action=waf.CfnWebACL.RuleActionProperty(block={}),
        visibility_config=_vis("BodySizeExceptMealPhoto"),
        statement=waf.CfnWebACL.StatementProperty(and_statement=waf.CfnWebACL.AndStatementProperty(statements=[
            big, waf.CfnWebACL.StatementProperty(not_statement=waf.CfnWebACL.NotStatementProperty(statement=photo))])))


class WafStack(cdk.Stack):
    def __init__(self, scope: Construct, cid: str, *, turn_rate_per_5min: int, **kw) -> None:
        super().__init__(scope, cid, **kw)
        # IP-keyed only: shared IPs (shelters, libraries) also get the app's per-session limits (design D13)
        turn_rate = waf.CfnWebACL.RuleProperty(
            name="TurnRatePerIp", priority=0, action=waf.CfnWebACL.RuleActionProperty(block={}), visibility_config=_vis("TurnRatePerIp"),
            statement=waf.CfnWebACL.StatementProperty(rate_based_statement=waf.CfnWebACL.RateBasedStatementProperty(
                limit=turn_rate_per_5min, aggregate_key_type="IP",
                scope_down_statement=waf.CfnWebACL.StatementProperty(byte_match_statement=waf.CfnWebACL.ByteMatchStatementProperty(
                    field_to_match=waf.CfnWebACL.FieldToMatchProperty(uri_path={}), positional_constraint="STARTS_WITH",
                    search_string="/api/turn", text_transformations=[waf.CfnWebACL.TextTransformationProperty(priority=0, type="NONE")])))))
        acl = waf.CfnWebACL(self, "WebAcl", scope="CLOUDFRONT", default_action=waf.CfnWebACL.DefaultActionProperty(allow={}),
                            visibility_config=_vis("FoodPathWebAcl"),
                            rules=[turn_rate, _managed("AWSManagedRulesAmazonIpReputationList", 1),
                                   _managed("AWSManagedRulesCommonRuleSet", 2, count=("SizeRestrictions_BODY",)),
                                   _managed("AWSManagedRulesKnownBadInputsRuleSet", 3), _body_limit(4)])
        self.web_acl_arn = acl.attr_arn
