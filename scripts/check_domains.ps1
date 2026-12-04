param([string[]]$names = @('getagentshop', 'theagentshop', 'myagentshop', 'agentshophq', 'agentshopai', 'agent-shop', 'agentshops', 'joinagentshop',
                           'useagentshop', 'agentshopapp', 'agentshopper', 'shopagent', 'agentstore', 'agentmart', 'agentmesh'))
# Registry RDAP: 404 means not registered. Route 53 is asked too, because it is where we would buy.
foreach ($n in $names) {
  $d = "$n.tech"
  $code = curl.exe -s -o NUL -w '%{http_code}' -m 15 "https://rdap.radix.host/rdap/domain/$d"
  $r53 = (aws route53domains check-domain-availability --domain-name $d --region us-east-1 --profile wanderwrap --query Availability --output text 2>&1) -join ''
  "{0,-22} registry={1,-12} route53={2}" -f $d, $(if ($code -eq '404') { 'FREE' } elseif ($code -eq '200') { 'taken' } else { "http $code" }), $r53
}
$p = aws route53domains list-prices --tld tech --region us-east-1 --profile wanderwrap --output json 2>&1 | ConvertFrom-Json
if ($p.Prices) { "Route 53 .tech price: register $($p.Prices[0].RegistrationPrice.Price) $($p.Prices[0].RegistrationPrice.Currency)/yr, renew $($p.Prices[0].RenewalPrice.Price)" }
