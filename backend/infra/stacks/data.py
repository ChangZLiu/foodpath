"""Data (design 6.1-6.3 and the profile/history design):
* DynamoDB table (on-demand, PITR, TTL): conversation state and usage counters; with userStore=dynamodb also
  profiles, plans and history (plus GSI1 for the admin user list).
* With userStore=postgres (default): Aurora PostgreSQL Serverless v2 for profiles, plans and history — scales to
  0 ACU when idle, reached through the Data API so the API Lambda needs no VPC. The cluster sits in a VPC with
  isolated subnets only (no NAT gateway, no cost). Schema migrations run after each deploy (a CDK trigger).
* KMS key for health/location fields; sites bucket whose raw/*.csv uploads trigger the converter Lambda.
* Pantry inventory CMS: Inventory table (pantries, staff assignments, daily lists), photos bucket (browser uploads by
  presigned POST, expired after photo_retention_days). The published snapshot goes to the sites bucket under inventory/."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import aws_cdk as cdk
from aws_cdk import aws_dynamodb as ddb
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_kms as kms
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_rds as rds
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3deploy
from aws_cdk import aws_s3_notifications as s3n
from aws_cdk import triggers
from constructs import Construct

BACKEND = Path(__file__).resolve().parents[2]
CODE_EXCLUDE = ["infra", "tests", "data", "models", "postman", "otp", "scripts", "*.env", "**/__pycache__", ".pytest_cache", ".venv",
                "Dockerfile*", "*.md"]
DEMO_VERSION = "demo-1"
PG_DATABASE = "foodpath"


class DataStack(cdk.Stack):
    def __init__(self, scope: Construct, cid: str, *, destroy: bool, seed_demo_sites: bool, user_store: str = "postgres",
                 aurora_max_acu: float = 2, aurora_auto_pause_minutes: int = 120, photo_retention_days: int = 30, **kw) -> None:
        super().__init__(scope, cid, **kw)
        if user_store not in ("postgres", "dynamodb"):
            raise ValueError("userStore must be postgres or dynamodb")
        self.user_store = user_store
        removal = cdk.RemovalPolicy.DESTROY if destroy else cdk.RemovalPolicy.RETAIN

        self.key = kms.Key(self, "FieldKey", description="FoodPath health-field envelope encryption", enable_key_rotation=True,
                           removal_policy=removal)
        self.table = ddb.Table(
            self, "Table", partition_key=ddb.Attribute(name="PK", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="SK", type=ddb.AttributeType.STRING), billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(point_in_time_recovery_enabled=True),
            time_to_live_attribute="expires_at", deletion_protection=not destroy, removal_policy=removal)
        if user_store == "dynamodb":
            self.table.add_global_secondary_index(
                index_name="GSI1", partition_key=ddb.Attribute(name="GSI1PK", type=ddb.AttributeType.STRING),
                sort_key=ddb.Attribute(name="GSI1SK", type=ddb.AttributeType.STRING),
                projection_type=ddb.ProjectionType.INCLUDE, non_key_attributes=["created_at", "language"])

        self.cluster = None
        if user_store == "postgres":
            # zones named explicitly so synth needs no AWS lookup (every commercial region has zones a and b)
            vpc = ec2.Vpc(self, "DbVpc", availability_zones=[f"{self.region}a", f"{self.region}b"], nat_gateways=0, subnet_configuration=[
                ec2.SubnetConfiguration(name="db", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED, cidr_mask=24)])
            self.cluster = rds.DatabaseCluster(
                self, "Accounts", engine=rds.DatabaseClusterEngine.aurora_postgres(version=rds.AuroraPostgresEngineVersion.VER_16_8),
                writer=rds.ClusterInstance.serverless_v2("writer"), serverless_v2_min_capacity=0,
                serverless_v2_max_capacity=aurora_max_acu, serverless_v2_auto_pause_duration=cdk.Duration.minutes(aurora_auto_pause_minutes),
                enable_data_api=True, credentials=rds.Credentials.from_generated_secret("foodpath_admin"),
                default_database_name=PG_DATABASE, vpc=vpc, vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
                storage_encrypted=True, backup=rds.BackupProps(retention=cdk.Duration.days(7)), deletion_protection=not destroy,
                removal_policy=cdk.RemovalPolicy.DESTROY if destroy else cdk.RemovalPolicy.SNAPSHOT)
            migrate = triggers.TriggerFunction(
                self, "Migrate", runtime=lambda_.Runtime.PYTHON_3_12, handler="foodpath.adapters.pg_migrate.handler",
                code=lambda_.Code.from_asset(str(BACKEND), exclude=CODE_EXCLUDE), timeout=cdk.Duration.minutes(5),
                environment=self.pg_env | {"PG_RESUME_WAIT_S": "240"}, execute_after=[self.cluster], execute_on_handler_change=True,
                log_group=logs.LogGroup(self, "MigrateLogs", retention=logs.RetentionDays.ONE_MONTH, removal_policy=cdk.RemovalPolicy.DESTROY))
            self.cluster.grant_data_api_access(migrate)
            cdk.CfnOutput(self, "DbClusterArn", value=self.cluster.cluster_arn)

        self.sites_bucket = s3.Bucket(
            self, "Sites", block_public_access=s3.BlockPublicAccess.BLOCK_ALL, encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True, versioned=True, removal_policy=removal, auto_delete_objects=destroy,
            lifecycle_rules=[s3.LifecycleRule(noncurrent_version_expiration=cdk.Duration.days(90))])

        converter = lambda_.Function(
            self, "Converter", runtime=lambda_.Runtime.PYTHON_3_12, handler="foodpath.ingestion.s3_handler.handler",
            code=lambda_.Code.from_asset(str(BACKEND), exclude=CODE_EXCLUDE), memory_size=512, timeout=cdk.Duration.minutes(2),
            environment={"SITES_BUCKET": self.sites_bucket.bucket_name, "SITES_PREFIX": "sites"},
            log_group=logs.LogGroup(self, "ConverterLogs", retention=logs.RetentionDays.ONE_MONTH, removal_policy=cdk.RemovalPolicy.DESTROY))
        self.sites_bucket.grant_read(converter, "raw/*")
        self.sites_bucket.grant_put(converter, "sites/*")
        self.sites_bucket.add_event_notification(s3.EventType.OBJECT_CREATED, s3n.LambdaDestination(converter),
                                                 s3.NotificationKeyFilter(prefix="raw/", suffix=".csv"))

        if seed_demo_sites:
            # fictional demo sites so a fresh deployment answers; turn off (-c seedDemoSites=false) once real data is
            # uploaded to raw/, or every deploy moves sites/current back to the demo file
            staging = Path(tempfile.mkdtemp(prefix="foodpath-sites-"))
            shutil.copy(BACKEND / "data" / "demo_sites.json.gz", staging / f"{DEMO_VERSION}.json.gz")
            s3deploy.BucketDeployment(self, "SeedDemoSites", destination_bucket=self.sites_bucket, destination_key_prefix="sites/",
                                      prune=False, sources=[s3deploy.Source.asset(str(staging)),
                                                            s3deploy.Source.data("current", f"{DEMO_VERSION}.json.gz")])

        # ----- pantry inventory CMS -----
        self.inventory_table = ddb.Table(
            self, "Inventory", partition_key=ddb.Attribute(name="PK", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="SK", type=ddb.AttributeType.STRING), billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(point_in_time_recovery_enabled=True),
            deletion_protection=not destroy, removal_policy=removal)
        self.photo_bucket = s3.Bucket(
            self, "PantryPhotos", block_public_access=s3.BlockPublicAccess.BLOCK_ALL, encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True, removal_policy=cdk.RemovalPolicy.DESTROY, auto_delete_objects=True,
            lifecycle_rules=[s3.LifecycleRule(expiration=cdk.Duration.days(photo_retention_days))],
            # browsers post photos straight here with a presigned POST (the policy pins key, type and size); GET for review
            cors=[s3.CorsRule(allowed_methods=[s3.HttpMethods.POST, s3.HttpMethods.GET], allowed_origins=["*"],
                              allowed_headers=["*"], max_age=3600)])

        cdk.CfnOutput(self, "TableName", value=self.table.table_name)
        cdk.CfnOutput(self, "InventoryTable", value=self.inventory_table.table_name)
        cdk.CfnOutput(self, "PhotoBucket", value=self.photo_bucket.bucket_name)
        cdk.CfnOutput(self, "SitesBucket", value=self.sites_bucket.bucket_name)

    @property
    def pg_env(self) -> dict:
        return {"PG_CLUSTER_ARN": self.cluster.cluster_arn, "PG_SECRET_ARN": self.cluster.secret.secret_arn, "PG_DATABASE": PG_DATABASE}
