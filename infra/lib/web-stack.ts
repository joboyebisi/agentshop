import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as cf from 'aws-cdk-lib/aws-cloudfront';
import * as origins from 'aws-cdk-lib/aws-cloudfront-origins';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as s3deploy from 'aws-cdk-lib/aws-s3-deployment';
import * as acm from 'aws-cdk-lib/aws-certificatemanager';
import * as route53 from 'aws-cdk-lib/aws-route53';
import * as targets from 'aws-cdk-lib/aws-route53-targets';
import * as fs from 'fs';
import * as path from 'path';
import { CoreDataStack } from './core-data-stack';
import { ApiStack } from './api-stack';
import { REPO_ROOT } from './shared';

interface Props extends cdk.StackProps { core: CoreDataStack; api: ApiStack }

/** WebStack: the static Next.js export on S3 + CloudFront (HTTPS). Runtime settings go into /config.json. */
export class WebStack extends cdk.Stack {
  public readonly url: string;

  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    const out = path.join(REPO_ROOT, 'apps', 'web', 'out');
    if (!fs.existsSync(path.join(out, 'index.html'))) throw new Error('Web app not built. Run: cd apps/web && npm run build');

    const bucket = new s3.Bucket(this, 'Site', {
      encryption: s3.BucketEncryption.S3_MANAGED, blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL, enforceSSL: true,
      removalPolicy: cdk.RemovalPolicy.DESTROY, autoDeleteObjects: true,
    });
    // /dashboard/ -> /dashboard/index.html (static export uses trailing slashes)
    const rewrite = new cf.Function(this, 'Rewrite', {
      code: cf.FunctionCode.fromInline(`function handler(event){var r=event.request,u=r.uri;
        var p=u.split('/');
        if(p[1]==='s'&&p[2]&&p[2].indexOf('.')===-1&&(p.length===3||(p.length===4&&p[3]===''))){r.uri='/s/index.html';return r;}
        if(u.endsWith('/')){r.uri=u+'index.html';}else if(p[p.length-1].indexOf('.')===-1){r.uri=u+'/index.html';}return r;}`),
      // No regex literals here: backslashes inside this TypeScript template string are stripped and would break the function.
    });
    const headers = new cf.ResponseHeadersPolicy(this, 'Headers', {
      securityHeadersBehavior: {
        contentTypeOptions: { override: true }, frameOptions: { frameOption: cf.HeadersFrameOption.DENY, override: true },
        referrerPolicy: { referrerPolicy: cf.HeadersReferrerPolicy.STRICT_ORIGIN_WHEN_CROSS_ORIGIN, override: true },
        strictTransportSecurity: { accessControlMaxAge: cdk.Duration.days(365), includeSubdomains: true, override: true },
      },
    });
    // Custom domain (optional): -c webDomain=shopagent.tech -c webCertArn=<us-east-1 ACM ARN> -c webZoneId=<Route 53 zone id>
    const domain = String(this.node.tryGetContext('webDomain') ?? '');
    const certArn = String(this.node.tryGetContext('webCertArn') ?? '');
    const zoneId = String(this.node.tryGetContext('webZoneId') ?? '');
    const names = domain && certArn ? [domain, `www.${domain}`] : undefined;
    const dist = new cf.Distribution(this, 'Cdn', {
      ...(names ? { domainNames: names, certificate: acm.Certificate.fromCertificateArn(this, 'Cert', certArn) } : {}),
      defaultRootObject: 'index.html',
      defaultBehavior: {
        origin: origins.S3BucketOrigin.withOriginAccessControl(bucket), viewerProtocolPolicy: cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        responseHeadersPolicy: headers, cachePolicy: cf.CachePolicy.CACHING_OPTIMIZED,
        functionAssociations: [{ function: rewrite, eventType: cf.FunctionEventType.VIEWER_REQUEST }],
      },
      errorResponses: [{ httpStatus: 403, responseHttpStatus: 404, responsePagePath: '/404.html' }, { httpStatus: 404, responseHttpStatus: 404, responsePagePath: '/404.html' }],
    });
    new s3deploy.BucketDeployment(this, 'Deploy', {
      destinationBucket: bucket, distribution: dist, distributionPaths: ['/*'], prune: true,
      sources: [
        s3deploy.Source.asset(out),
        s3deploy.Source.jsonData('config.json', {
          apiUrl: props.api.api.url.replace(/\/$/, ''), userPoolId: props.core.userPool.userPoolId, userPoolClientId: props.core.userPoolClient.userPoolClientId,
          authDomain: `${props.core.authDomainPrefix}.auth.${this.region}.amazoncognito.com`,
          googleEnabled: Boolean(this.node.tryGetContext('googleClientId')),
        }),
      ],
    });
    if (names && zoneId) {
      const zone = route53.HostedZone.fromHostedZoneAttributes(this, 'Zone', { hostedZoneId: zoneId, zoneName: domain });
      const target = route53.RecordTarget.fromAlias(new targets.CloudFrontTarget(dist));
      for (const [i, n] of names.entries()) {
        new route53.ARecord(this, `A${i}`, { zone, recordName: n, target });
        new route53.AaaaRecord(this, `Aaaa${i}`, { zone, recordName: n, target });
      }
    }
    this.url = names ? `https://${domain}` : `https://${dist.distributionDomainName}`;
    new cdk.CfnOutput(this, 'WebUrl', { value: this.url });
  }
}
