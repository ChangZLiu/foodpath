"""Cognito user pools: FoodPath's (design D9), and a separate one for the pantry inventory CMS (below). Email sign-in for a personal deployment: the design's phone/SMS factor (D10) needs
SNS sandbox exit and US sender registration first. With email as the username attribute Cognito's username equals the
`sub`, which is what the API's account deletion relies on."""
from __future__ import annotations

import aws_cdk as cdk
from aws_cdk import aws_cognito as cognito
from constructs import Construct

ADMIN_GROUP = "admin"


class AuthStack(cdk.Stack):
    def __init__(self, scope: Construct, cid: str, *, destroy: bool, self_sign_up: bool = False, **kw) -> None:
        super().__init__(scope, cid, **kw)
        # self_sign_up=False: only an administrator creates accounts (scripts/create-user.sh); anyone calling Cognito's
        # SignUp is refused. Turn on (-c selfSignUp=true) when FoodPath opens to the public.
        self.pool = cognito.UserPool(
            self, "Users", self_sign_up_enabled=self_sign_up, sign_in_aliases=cognito.SignInAliases(email=True),
            auto_verify=cognito.AutoVerifiedAttrs(email=True), sign_in_case_sensitive=False,
            # an email change takes effect only once the code sent to the new address is confirmed (the account page),
            # so a typo cannot lock the person out; phone_number is stored unverified (no SMS yet)
            keep_original=cognito.KeepOriginalAttrs(email=True),
            password_policy=cognito.PasswordPolicy(min_length=10, require_symbols=False),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY, feature_plan=cognito.FeaturePlan.ESSENTIALS,
            deletion_protection=not destroy, removal_policy=cdk.RemovalPolicy.DESTROY if destroy else cdk.RemovalPolicy.RETAIN)
        self.client = self.pool.add_client(
            "Web", generate_secret=False, prevent_user_existence_errors=True,
            auth_flows=cognito.AuthFlow(user_srp=True, user_password=True),   # user_password: Postman / curl testing
            access_token_validity=cdk.Duration.hours(1), id_token_validity=cdk.Duration.hours(1),
            refresh_token_validity=cdk.Duration.days(30))
        cognito.CfnUserPoolGroup(self, "AdminGroup", user_pool_id=self.pool.user_pool_id, group_name=ADMIN_GROUP,
                                 description="FoodPath administrators (/api/admin/*)")
        cdk.CfnOutput(self, "UserPoolId", value=self.pool.user_pool_id)
        cdk.CfnOutput(self, "UserPoolClientId", value=self.client.user_pool_client_id)

        # ----- the pantry inventory CMS: its own pool, so FoodPath accounts and CMS accounts are separate systems -----
        # No self sign-up and no Cognito invitation emails: the API creates an account only when someone registers
        # from an invite link (AdminCreateUser + AdminSetUserPassword); administrators via scripts/create-cms-admin.sh.
        self.cms_pool = cognito.UserPool(
            self, "CmsUsers", user_pool_name=f"{cid}-cms", self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(email=True), sign_in_case_sensitive=False,
            password_policy=cognito.PasswordPolicy(min_length=10, require_symbols=False),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY, feature_plan=cognito.FeaturePlan.ESSENTIALS,
            user_verification=cognito.UserVerificationConfig(email_subject="Your FoodPath pantry inventory code",
                                                             email_body="Your FoodPath pantry inventory code is {####}"),
            deletion_protection=not destroy, removal_policy=cdk.RemovalPolicy.DESTROY if destroy else cdk.RemovalPolicy.RETAIN)
        self.cms_client = self.cms_pool.add_client(
            "CmsWeb", generate_secret=False, prevent_user_existence_errors=True,
            auth_flows=cognito.AuthFlow(user_srp=True, user_password=True),
            access_token_validity=cdk.Duration.hours(1), id_token_validity=cdk.Duration.hours(1),
            refresh_token_validity=cdk.Duration.days(30))
        cognito.CfnUserPoolGroup(self, "CmsAdminGroup", user_pool_id=self.cms_pool.user_pool_id, group_name=ADMIN_GROUP,
                                 description="Pantry inventory CMS administrators (every pantry)")
        cdk.CfnOutput(self, "CmsUserPoolId", value=self.cms_pool.user_pool_id)
        cdk.CfnOutput(self, "CmsUserPoolClientId", value=self.cms_client.user_pool_client_id)
