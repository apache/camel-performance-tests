#!/usr/bin/env python3
"""Builds the round-2 stepwise set from the examples' "Build it step by step" README sections: steps-ladder/<name>.json
and stepwise-ladder/<name>/ (the project as it is after the README's step 1, plus the seeds).

Each steps file has the shape agent_mcp_stepwise.py reads (project, route_file, props_file, wait_seconds, steps with
request/check/reference) plus "initial": the files of the starting project. The README's step 1 is the starting state;
steps 2..N are the requests. Checks: log_regex (a regex or a list, all must match an INFO record), log_not_regex,
file_regex (the route file), props_regex, files {name: regex}, errors_ok, min_errors.

Usage: gen_stepwise.py            writes every steps file and project
       gen_stepwise.py <name>     rewrites one example's steps file and resets its project (the runner does this per pass)
"""
import datetime, json, os, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
STEPS_DIR = os.path.join(HERE, "steps-ladder")
# Claus, Nov 2: four examples passed every step in all 21 runs of r23 to r25; they run once a week, in steps-weekly/,
# so the nightly ladder has time for the new examples. Claus, Nov 11: six more, whose every step passed in 95% or more
# of the 26 runs of r28 to r31 (connect-stock-api, contracts-openapi-client, fail-well-circuit-breaker,
# transform-csv-to-json, transform-json-transform, transform-xslt: 20 steps, about 18 of the 37 minutes of a round)
WEEKLY = "steps-weekly"
# CAMEL-25670: dev mode with --source-dir reloads the routes for every file they write into the project's own folders
# (connect-file-processing reloaded every 2 s, r13); camel.jbang.dataDir leaves those folders out (Camel 4.24)
DATA_DIR = "camel.jbang.dataDir="
PROJECTS = os.path.join(HERE, "stepwise-ladder")
SEEDS = os.path.join(HERE, "seed")

def route(rid, frm, steps, extra=""):
    return "- route:\n    id: " + rid + "\n    from:\n" + frm + "      steps:\n" + steps + extra

TIMER5 = "      uri: timer\n      parameters:\n        timerName: orders\n        period: 5000\n"
FILE_ORDERS = "      uri: file\n      parameters:\n        directoryName: orders\n        noop: true\n        sortBy: \"file:name\"\n"
FILE_INBOX = "      uri: file\n      parameters:\n        directoryName: inbox\n        noop: true\n        include: \".*\\\\.xml\"\n"
UNMARSHAL = "        - unmarshal:\n            json:\n              library: Jackson\n"

def log(msg, indent="        "):
    return indent + "- log:\n" + indent + "    message: \"" + msg + "\"\n"

EXAMPLES = []

# ---------------------------------------------------------------- run/order-generator
ON_JAVA_V1 = """package camel.example;

import java.util.concurrent.atomic.AtomicInteger;

public class OrderNumber {

    private final AtomicInteger counter = new AtomicInteger(1000);

    public String next() {
        return "ORD-" + counter.incrementAndGet();
    }
}
"""
ON_JAVA_V2 = """package camel.example;

import java.util.concurrent.atomic.AtomicInteger;

public class OrderNumber {

    private final AtomicInteger counter = new AtomicInteger();

    public void setStart(int start) {
        counter.set(start - 1);
    }

    public String next() {
        return "ORD-" + counter.incrementAndGet();
    }
}
"""
BEANS_V1 = "- beans:\n    - name: orderNumber\n      type: \"camel.example.OrderNumber\"\n"
BEANS_V2 = BEANS_V1 + "      properties:\n        start: \"{{order.first-number}}\"\n"
OG = "order-generator.camel.yaml"
og_s2 = route("order-generator", TIMER5,
              "        - setVariable:\n            name: orderId\n            expression:\n              constant:\n                expression: ORD-1001\n"
              + log("New order ${variable.orderId}"))
og_s3 = route("order-generator", TIMER5,
              "        - setVariable:\n            name: orderId\n            expression:\n              method:\n                ref: orderNumber\n                method: next\n"
              + log("New order ${variable.orderId}"))
OG_BODY = ("        - setBody:\n            expression:\n              simple:\n                expression: |-\n"
           "                  {\"orderId\": \"${variable.orderId}\", \"customer\": \"C-${random(100,999)}\", \"country\": \"DK\",\n"
           "                   \"lines\": [{\"sku\": \"CAMEL-TSHIRT\", \"qty\": ${random(1,3)}, \"price\": 19.95}], \"status\": \"paid\"}\n")
og_s4 = route("order-generator", TIMER5,
              "        - setVariable:\n            name: orderId\n            expression:\n              method:\n                ref: orderNumber\n                method: next\n"
              + OG_BODY + log("New order ${variable.orderId}: ${body}"))
og_s5 = og_s4.replace("period: 5000", "period: \"{{order.period}}\"")
EXAMPLES.append({
    "name": "run-order-generator", "route_file": OG, "props_file": "application.properties", "wait_seconds": 13,
    "initial": {OG: route("order-generator", TIMER5, log("New order")), "application.properties": ""},
    "steps": [
        {"request": "Set a variable orderId to a constant ORD-1001 and log \"New order ${variable.orderId}\".",
         "check": {"file_regex": "setHeader|setVariable", "log_regex": "New order ORD-1001"},
         "reference": {OG: og_s2}},
        {"request": "Add a Java class OrderNumber (package camel.example) with a method next() that returns \"ORD-\" and a counter starting at 1001, declare it as the bean orderNumber in beans.yaml, and set the orderId variable from the bean's method instead of the constant. A new Java class needs a restart of the integration to be compiled; it is restarted after your change.",
         "restart": True,
         "check": {"file_regex": "method|bean:orderNumber", "files": {"OrderNumber.java": "next\\(\\)", "beans.yaml": "orderNumber"}, "log_regex": "New order ORD-1002"},
         "reference": {"OrderNumber.java": ON_JAVA_V1, "beans.yaml": BEANS_V1, OG: og_s3}},
        {"request": "Set the body to a JSON order with the order id, a random customer (C- and a random number) and one line with sku CAMEL-TSHIRT and a random qty, and log \"New order <id>: <body>\".",
         "check": {"file_regex": "random", "log_regex": "New order ORD-\\d+.*\"orderId\"\\s*:\\s*\"ORD-\\d+\".*\"customer\"\\s*:\\s*\"C-\\d+\""},
         "reference": {OG: og_s4}},
        {"request": "Move the timer period (order.period=5000) and the first order number (order.first-number=1001) to application.properties, and use them as {{order.period}} in the route and as a start property of the bean in beans.yaml (the class gets a setStart(int) that the counter starts from). The changed class needs a restart; it is restarted after your change.",
         "restart": True,
         "check": {"props_regex": "order\\.period\\s*=\\s*5000", "file_regex": "\\{\\{order\\.period\\}\\}", "files": {"beans.yaml": "order\\.first-number", "OrderNumber.java": "setStart"}, "log_regex": "New order ORD-100[1-9]"},
         "reference": {"application.properties": "order.period=5000\norder.first-number=1001\n", "OrderNumber.java": ON_JAVA_V2, "beans.yaml": BEANS_V2, OG: og_s5}},
    ]})

# ---------------------------------------------------------------- run/nightly-report
NR = "nightly-report.camel.yaml"
TIMER10 = "      uri: timer\n      parameters:\n        timerName: report\n        period: 10000\n"
CRON = "      uri: cron\n      parameters:\n        name: report\n        schedule: \"0/10 * * * * ?\"\n"
CRON_P = "      uri: cron\n      parameters:\n        name: report\n        schedule: \"{{report.schedule}}\"\n"
MSG1 = "Inventory report: 120 T-shirts and 45 mugs in stock"
MSG2 = "Inventory report ${date:now:yyyy-MM-dd HH:mm:ss}: 120 T-shirts and 45 mugs in stock"
MSG3 = "Inventory report ${date:now:yyyy-MM-dd HH:mm:ss}: {{inventory.tshirt}} T-shirts and {{inventory.mug}} mugs in stock"
EXAMPLES.append({
    "name": "run-nightly-report", "route_file": NR, "props_file": "application.properties", "wait_seconds": 20,
    "initial": {NR: route("nightly-report", TIMER10, log(MSG1)), "application.properties": ""},
    "steps": [
        {"request": "Replace the timer with the cron component and the schedule 0/10 * * * * ? so the report keeps coming every ten seconds.",
         "check": {"file_regex": "cron", "log_regex": "Inventory report"}, "reference": {NR: route("nightly-report", CRON, log(MSG1))}},
        {"request": "Add the current time to the message with ${date:now:yyyy-MM-dd HH:mm:ss}.",
         "check": {"log_regex": "(?s)(?=.*Inventory report)(?=.*\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2})"}, "reference": {NR: route("nightly-report", CRON, log(MSG2))}},
        {"request": "Move the schedule and the two stock counts to application.properties (report.schedule, inventory.tshirt=120, inventory.mug=45) and use them as {{...}} placeholders in the route.",
         "check": {"props_regex": "report\\.schedule\\s*=", "file_regex": "\\{\\{report\\.schedule\\}\\}", "log_regex": "120 T-shirts and 45 mugs"},
         "reference": {NR: route("nightly-report", CRON_P, log(MSG3)), "application.properties": "report.schedule=0/10 * * * * ?\ninventory.tshirt=120\ninventory.mug=45\n"}},
        {"request": "Change the schedule to 0 0 2 * * ? so the report runs at two in the morning every night.",
         # camel-cron reads + as a space (CronComponent), so 0+0+2+*+*+? is the same schedule (r23: 3 of 3 fails)
         "check": {"props_regex": "report\\.schedule\\s*=\\s*0[ +]0[ +]2[ +]\\*[ +]\\*[ +]\\?"},
         "reference": {"application.properties": "report.schedule=0 0 2 * * ?\ninventory.tshirt=120\ninventory.mug=45\n"}},
    ]})

# ---------------------------------------------------------------- run/properties-and-profiles
PP = "properties-and-profiles.camel.yaml"
TIMER3 = "      uri: timer\n      parameters:\n        timerName: welcome\n        period: 3000\n"
TIMER3_P = TIMER3.replace("period: 3000", "period: \"{{welcome.period}}\"")
EXAMPLES.append({
    "name": "run-properties-and-profiles", "steps_dir": WEEKLY, "route_file": PP, "props_file": "application.properties", "wait_seconds": 8,
    "initial": {PP: route("welcome", TIMER3, log("Welcome to Camel Shop")), "application.properties": ""},
    "steps": [
        {"request": "Move the shop name to application.properties as shop.name=Camel Shop and use {{shop.name}} in the message.",
         "check": {"props_regex": "shop\\.name\\s*=", "file_regex": "\\{\\{shop\\.name\\}\\}", "log_regex": "Welcome to Camel Shop"},
         "reference": {PP: route("welcome", TIMER3, log("Welcome to {{shop.name}}")), "application.properties": "shop.name=Camel Shop\n"}},
        {"request": "Add shop.currency=EUR the same way and mention it in the message: \"Welcome to <name>, prices in <currency>\".",
         "check": {"props_regex": "shop\\.currency\\s*=\\s*EUR", "log_regex": "Welcome to Camel Shop, prices in EUR"},
         "reference": {PP: route("welcome", TIMER3, log("Welcome to {{shop.name}}, prices in {{shop.currency}}")), "application.properties": "shop.name=Camel Shop\nshop.currency=EUR\n"}},
        {"request": "Create application-prod.properties with shop.name=Camel Shop and shop.currency=USD, and change application.properties to the development values shop.name=Camel Shop (development) and shop.currency=EUR, so that running with --profile=prod changes the message.",
         "check": {"files": {"application-prod.properties": "shop\\.currency\\s*=\\s*USD"}, "props_regex": "development", "log_regex": "Welcome to Camel Shop \\(development\\), prices in EUR"},
         "reference": {"application.properties": "shop.name=Camel Shop (development)\nshop.currency=EUR\n", "application-prod.properties": "shop.name=Camel Shop\nshop.currency=USD\n"}},
        {"request": "Move the timer period to a property welcome.period=3000 that only application.properties has, and use it in the route.",
         "check": {"props_regex": "welcome\\.period\\s*=\\s*3000", "file_regex": "\\{\\{welcome\\.period\\}\\}", "log_regex": "Welcome to Camel Shop"},
         "reference": {PP: route("welcome", TIMER3_P, log("Welcome to {{shop.name}}, prices in {{shop.currency}}")), "application.properties": "shop.name=Camel Shop (development)\nshop.currency=EUR\nwelcome.period=3000\n"}},
    ]})

# ---------------------------------------------------------------- transform/json-transform
JT = "json-transform.camel.yaml"
TIMER1 = "      uri: timer\n      parameters:\n        timerName: order\n        repeatCount: 1\n"
BODY_FILE = "        - setBody:\n            expression:\n              constant:\n                expression: \"resource:file:order.json\"\n"
H_ID = "        - setVariable:\n            name: orderId\n            expression:\n              jsonpath:\n                expression: \"$.orderId\"\n"
H_COUNT = "        - setVariable:\n            name: itemCount\n            expression:\n              jsonpath:\n                expression: \"$.lines.length()\"\n"
def jq(expr):
    return ("        - transform:\n            expression:\n              jq:\n                expression: \"" + expr + "\"\n                resultType: java.lang.String\n")
JQ_FULL = "{order: .orderId, country: .country, pick: [.lines[] | {sku: .sku, qty: .qty}]}"
EXAMPLES.append({
    "name": "transform-json-transform", "steps_dir": WEEKLY, "route_file": JT, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "transform-json-transform",
    "initial": {JT: route("json-transform", TIMER1, BODY_FILE + log("Order: ${body}")), "application.properties": ""},
    "steps": [
        {"request": "Read the order id into a variable orderId with a jsonpath expression $.orderId and log the message \"Order ${variable.orderId}: ${body}\" (it reads Order ORD-1001: followed by the order JSON).",
         "check": {"file_regex": "jsonpath", "log_regex": "Order ORD-1001: \\{"},
         "reference": {JT: route("json-transform", TIMER1, BODY_FILE + H_ID + log("Order ${variable.orderId}: ${body}"))}},
        {"request": "Add the number of lines as a variable itemCount with jsonpath $.lines.length() and log \"Order <id> with <count> lines: <body>\".",
         "check": {"log_regex": "Order ORD-1001 with 2 lines"},
         "reference": {JT: route("json-transform", TIMER1, BODY_FILE + H_ID + H_COUNT + log("Order ${variable.orderId} with ${variable.itemCount} lines: ${body}"))}},
        {"request": "Add a transform step with a jq expression that keeps only the order id as {order: .orderId} (result type java.lang.String), and log the result as \"Pick list for the warehouse: <body>\".",
         "check": {"file_regex": "jq", "log_regex": "Pick list for the warehouse: \\{\\s*\"order\"\\s*:\\s*\"ORD-1001\"\\s*\\}"},
         "reference": {JT: route("json-transform", TIMER1, BODY_FILE + H_ID + H_COUNT + log("Order ${variable.orderId} with ${variable.itemCount} lines: ${body}") + jq("{order: .orderId}") + log("Pick list for the warehouse: ${body}"))}},
        {"request": "Extend the jq expression with the country and a pick list of sku and qty per line: {order: .orderId, country: .country, pick: [.lines[] | {sku: .sku, qty: .qty}]}.",
         "check": {"log_regex": ["\"country\"\\s*:\\s*\"DK\"", "\"sku\"\\s*:\\s*\"CAMEL-TSHIRT\""]},
         "reference": {JT: route("json-transform", TIMER1, BODY_FILE + H_ID + H_COUNT + log("Order ${variable.orderId} with ${variable.itemCount} lines: ${body}") + jq(JQ_FULL) + log("Pick list for the warehouse: ${body}"))}},
    ]})

# ---------------------------------------------------------------- transform/xml-to-json
XJ = "xml-to-json.camel.yaml"
XML2 = """<?xml version="1.0" encoding="UTF-8"?>
<order id="ORD-1002" country="DE">
  <customer>C-207</customer>
  <line sku="CAMEL-MUG" qty="3" price="9.50"/>
  <status>paid</status>
</order>
"""
EXAMPLES.append({
    "name": "transform-xml-to-json", "steps_dir": WEEKLY, "route_file": XJ, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "transform-xml-to-json",
    "initial": {XJ: route("xml-to-json", FILE_INBOX, log("Supplier order as XML: ${body}")), "application.properties": ""},
    "steps": [
        {"request": "Add an unmarshal step with jacksonXml and log the body after it as \"Supplier order as a map: <body>\" (it is a map now).",
         "check": {"file_regex": "jacksonXml", "log_regex": "Supplier order as a map: \\{.*(\\bid|orderId)=ORD-1001"},
         "reference": {XJ: route("xml-to-json", FILE_INBOX, log("Supplier order as XML: ${body}") + "        - unmarshal:\n            jacksonXml: {}\n" + log("Supplier order as a map: ${body}"))}},
        {"request": "Add a marshal step with the json data format (library Jackson) after the unmarshal and log again: \"The same order as JSON: <body>\".",
         "check": {"file_regex": "marshal:\\s*\\n\\s*json", "log_regex": "The same order as JSON: \\{.*\"(id|orderId)\"\\s*:\\s*\"ORD-1001\""},
         "reference": {XJ: route("xml-to-json", FILE_INBOX, log("Supplier order as XML: ${body}") + "        - unmarshal:\n            jacksonXml: {}\n" + "        - marshal:\n            json:\n              library: Jackson\n" + log("The same order as JSON: ${body}"))}},
        {"request": "Drop a second supplier order into inbox as supplier-order-2.xml: order ORD-1002 from DE, customer C-207, one line of 3 CAMEL-MUG at 9.50, status paid. The running route converts it too.",
         "check": {"files": {"inbox/supplier-order-2.xml": "ORD-1002"}, "log_regex": "The same order as JSON: \\{.*ORD-1002"},
         "reference": {"inbox/supplier-order-2.xml": XML2}},
    ]})

# ---------------------------------------------------------------- transform/xslt
XS = "xslt.camel.yaml"
XSL_HEAD = "<?xml version=\"1.0\"?>\n<xsl:stylesheet version=\"1.0\" xmlns:xsl=\"http://www.w3.org/1999/XSL/Transform\">\n  <xsl:output method=\"xml\" indent=\"yes\"/>\n  <xsl:template match=\"/order\">\n"
XSL_TAIL = "  </xsl:template>\n</xsl:stylesheet>\n"
XSL_V1 = XSL_HEAD + "    <packingSlip order=\"{@id}\" customer=\"{customer}\" country=\"{@country}\"/>\n" + XSL_TAIL
XSL_V2 = XSL_HEAD + "    <packingSlip order=\"{@id}\" customer=\"{customer}\" country=\"{@country}\">\n      <xsl:for-each select=\"line\">\n        <item sku=\"{@sku}\" pieces=\"{@qty}\"/>\n      </xsl:for-each>\n    </packingSlip>\n" + XSL_TAIL
XSL_V3 = XSL_HEAD + "    <packingSlip order=\"{@id}\" customer=\"{customer}\" country=\"{@country}\">\n      <xsl:for-each select=\"line\">\n        <item sku=\"{@sku}\" pieces=\"{@qty}\"/>\n      </xsl:for-each>\n      <pieces><xsl:value-of select=\"sum(line/@qty)\"/></pieces>\n    </packingSlip>\n" + XSL_TAIL
XSLT_STEP = "        - to:\n            uri: xslt\n            parameters:\n              resourceUri: packing-slip.xsl\n"
xs_route = route("xslt", FILE_INBOX, XSLT_STEP + log("Packing slip: ${body}"))
EXAMPLES.append({
    "name": "transform-xslt", "steps_dir": WEEKLY, "route_file": XS, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "transform-xslt", "exclude_seeds": ["packing-slip.xsl"],
    "initial": {XS: route("xslt", FILE_INBOX, log("Supplier order: ${body}")), "application.properties": ""},
    "steps": [
        {"request": "Add a to: xslt step with a stylesheet packing-slip.xsl (next to the route) that turns the order into a packingSlip root element carrying the order id, the customer and the country as attributes, and log \"Packing slip: <body>\".",
         "check": {"file_regex": "xslt", "files": {"packing-slip.xsl": "packingSlip"}, "log_regex": "<packingSlip[^>]*ORD-1001"},
         "reference": {XS: xs_route, "packing-slip.xsl": XSL_V1}},
        {"request": "In the stylesheet, add a for-each over the order's line elements writing one item element each, with the sku and the qty as pieces.",
         "check": {"files": {"packing-slip.xsl": "for-each"}, "log_regex": "(?s)<item.{0,120}CAMEL-TSHIRT"},
         "reference": {"packing-slip.xsl": XSL_V2}},
        {"request": "Add an element named pieces with the total number of pieces, using sum() over the lines' qty.",
         "check": {"files": {"packing-slip.xsl": "sum\\("}, "log_regex": "(?s)<pieces.{0,20}3"},
         "reference": {"packing-slip.xsl": XSL_V3}},
    ]})

# ---------------------------------------------------------------- route/content-based-router
CB = "content-based-router.camel.yaml"
def when(expr, msg):
    return ("              - expression:\n                  simple:\n                    expression: \"" + expr + "\"\n                steps:\n" + log(msg, "                  "))
CB_OTHER = "            otherwise:\n              steps:\n" + log("Order ${body[orderId]} from ${body[country]}: export, customs declaration needed", "                ")
CB_DK = when("${body[country]} == 'DK'", "Order ${body[orderId]} from ${body[country]}: local delivery from the Copenhagen warehouse")
CB_EU = when("${body[country]} in 'DE,SE,NL,FR'", "Order ${body[orderId]} from ${body[country]}: EU shipping, no customs")
cb_s2 = route("content-based-router", FILE_ORDERS, UNMARSHAL + "        - choice:\n            when:\n" + CB_DK + CB_OTHER)
cb_s3 = route("content-based-router", FILE_ORDERS, UNMARSHAL + "        - choice:\n            when:\n" + CB_DK + CB_EU + CB_OTHER)
ORDER_1004 = "{\"orderId\": \"ORD-1004\", \"customer\": \"C-318\", \"country\": \"SE\", \"status\": \"paid\", \"lines\": [{\"sku\": \"CAMEL-CAP\", \"qty\": 2, \"price\": 14.00}]}\n"
EXAMPLES.append({
    "name": "route-content-based-router", "steps_dir": WEEKLY, "route_file": CB, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "route-content-based-router",
    "initial": {CB: route("content-based-router", FILE_ORDERS, UNMARSHAL + log("Order ${body[orderId]} from ${body[country]}")), "application.properties": ""},
    "steps": [
        {"request": "Add a choice with one when for the country DK (local delivery from the Copenhagen warehouse) and an otherwise (export, customs declaration needed), each logging a different line with the order id and the country.",
         "check": {"file_regex": "otherwise", "log_regex": ["(?is)(?=.*ORD-1001)(?=.*(local|copenhagen))", "(?is)(?=.*ORD-1003)(?=.*(export|customs))"]},
         "reference": {CB: cb_s2}},
        {"request": "Add a second when for the EU countries with the simple operator in 'DE,SE,NL,FR', logging EU shipping with no customs.",
         "check": {"file_regex": "in 'DE,SE,NL,FR'|in \\\\\"DE,SE,NL,FR\\\\\"", "log_regex": "(?is)(?=.*ORD-1002)(?=.*(EU|no customs))"},
         "reference": {CB: cb_s3}},
        {"request": "Add a fourth order file orders/order-1004.json for a Swedish customer (ORD-1004, customer C-318, country SE, status paid, one line) and check the log shows it taking the EU branch.",
         "check": {"files": {"orders/order-1004.json": "\"SE\""}, "log_regex": "(?is)(?=.*ORD-1004)(?=.*(EU|no customs))"},
         "reference": {"orders/order-1004.json": ORDER_1004}},
    ]})

# ---------------------------------------------------------------- route/order-lines
OL = "order-lines.camel.yaml"
OL_HDR = "        - setVariable:\n            name: orderId\n            expression:\n              simple:\n                expression: \"${body[orderId]}\"\n"
def split(inner):
    return "        - split:\n            expression:\n              simple:\n                expression: \"${body[lines]}\"\n            steps:\n" + inner
ol_s2 = route("order-lines", FILE_ORDERS, UNMARSHAL + log("Order ${body[orderId]} with ${body[lines].size()} line(s)") + split(log("  pick ${body[qty]} x ${body[sku]}", "              ")))
ol_s3 = route("order-lines", FILE_ORDERS, UNMARSHAL + OL_HDR + log("Order ${variable.orderId} with ${body[lines].size()} line(s)") + split(log("  pick ${body[qty]} x ${body[sku]} for ${variable.orderId}", "              ")))
ol_s4 = ol_s3 + log("Order ${variable.orderId}: all ${body[lines].size()} line(s) sent to picking")
EXAMPLES.append({
    "name": "route-order-lines", "steps_dir": WEEKLY, "route_file": OL, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "route-order-lines",
    "initial": {OL: route("order-lines", FILE_ORDERS, UNMARSHAL + log("Order ${body[orderId]} with ${body[lines].size()} line(s)")), "application.properties": ""},
    "steps": [
        {"request": "Add a split over the order's lines (${body[lines]}) and inside it log the message \"  pick ${body[qty]} x ${body[sku]}\" for each line (it reads   pick 2 x CAMEL-TSHIRT).",
         "check": {"file_regex": "split", "log_regex": "pick 2 x CAMEL-TSHIRT"},
         "reference": {OL: ol_s2}},
        {"request": "Keep the order id in a variable orderId before the split and use it in the pick line: \"  pick <qty> x <sku> for <orderId>\".",
         "check": {"file_regex": "setHeader|setVariable", "log_regex": "pick 2 x CAMEL-TSHIRT for ORD-1001"},
         "reference": {OL: ol_s3}},
        {"request": "After the split, log a confirmation \"Order <orderId>: all <n> line(s) sent to picking\"; the body is the whole order again there.",
         "check": {"log_regex": "Order ORD-1001: all 2 line\\(s\\) sent to picking"},
         "reference": {OL: ol_s4}},
    ]})

# ---------------------------------------------------------------- route/filter-and-multicast
FM = "filter-and-multicast.camel.yaml"
FM_LOG = log("Order ${body[orderId]} received, status ${body[status]}")
def filt(inner):
    return "        - filter:\n            expression:\n              simple:\n                expression: \"${body[status]} == 'paid'\"\n            steps:\n" + inner
def multicast(parallel):
    return ("              - multicast:\n" + ("                  parallelProcessing: true\n" if parallel else "")
            + "                  steps:\n                    - to:\n                        uri: direct\n                        parameters:\n                          name: warehouse\n"
            + "                    - to:\n                        uri: direct\n                        parameters:\n                          name: invoicing\n")
DIRECTS = ("- route:\n    id: warehouse\n    from:\n      uri: direct\n      parameters:\n        name: warehouse\n      steps:\n" + log("Warehouse: pick ${body[lines].size()} line(s) for ${body[orderId]}")
           + "- route:\n    id: invoicing\n    from:\n      uri: direct\n      parameters:\n        name: invoicing\n      steps:\n" + log("Invoicing: bill customer ${body[customer]} for ${body[orderId]}"))
fm_s2 = route("filter-and-multicast", FILE_ORDERS, UNMARSHAL + FM_LOG + filt(log("Order ${body[orderId]} is paid: forwarding to the departments", "              ")))
fm_s3 = route("filter-and-multicast", FILE_ORDERS, UNMARSHAL + FM_LOG + filt(multicast(False)), DIRECTS)
fm_s4 = route("filter-and-multicast", FILE_ORDERS, UNMARSHAL + FM_LOG + filt(multicast(True)), DIRECTS)
EXAMPLES.append({
    "name": "route-filter-and-multicast", "route_file": FM, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "route-filter-and-multicast",
    "initial": {FM: route("filter-and-multicast", FILE_ORDERS, UNMARSHAL + FM_LOG), "application.properties": ""},
    "steps": [
        {"request": "Keep the received log, and after it add a filter that only lets paid orders through (status == 'paid') and log inside it \"Order <id> is paid: forwarding to the departments\"; the pending order must not appear in that inner log.",
         "check": {"file_regex": "filter", "log_regex": ["ORD-1001 is paid", "ORD-1003 received, status pending"], "log_not_regex": "ORD-1003 is paid"},
         "reference": {FM: fm_s2}},
        {"request": "Add two routes, direct:warehouse (logs \"Warehouse: pick <n> line(s) for <id>\") and direct:invoicing (logs \"Invoicing: bill customer <customer> for <id>\"), and inside the filter replace the log with a multicast to both.",
         "check": {"file_regex": "multicast", "log_regex": ["Warehouse: pick 2 line\\(s\\) for ORD-1001", "Invoicing: bill customer C-482 for ORD-1001"], "log_not_regex": "(Warehouse|Invoicing).*ORD-1003"},
         "reference": {FM: fm_s3}},
        {"request": "Add parallelProcessing: true to the multicast so both departments get the order at the same moment.",
         "check": {"file_regex": "parallelProcessing:\\s*[\"']?true", "log_regex": ["Warehouse: pick 2 line\\(s\\) for ORD-1001", "Invoicing: bill customer C-482 for ORD-1001"]},
         "reference": {FM: fm_s4}},
    ]})

# ---------------------------------------------------------------- fail-well/circuit-breaker
CBR = "circuit-breaker.camel.yaml"
TIMER_STOCK = "      uri: timer\n      parameters:\n        timerName: stock\n        period: 1000\n        includeMetadata: true\n"
SUPPLIER_OK = ("- route:\n    id: supplier\n    errorHandler:\n      noErrorHandler: {}\n    from:\n      uri: direct:supplier\n      steps:\n"
               "        - setBody:\n            expression:\n              simple:\n                expression: \"CAMEL-MUG: ${random(20,60)} in stock at the supplier\"\n")
SUPPLIER_FAIL = ("- route:\n    id: supplier\n    errorHandler:\n      noErrorHandler: {}\n    from:\n      uri: direct:supplier\n      steps:\n"
                 "        - choice:\n            when:\n              - expression:\n                  simple:\n                    expression: \"${header.CamelTimerCounter} > 3 && ${header.CamelTimerCounter} <= 12\"\n"
                 "                steps:\n                  - throwException:\n                      exceptionType: java.net.ConnectException\n                      message: \"supplier unreachable\"\n"
                 "            otherwise:\n              steps:\n                - setBody:\n                    expression:\n                      simple:\n                        expression: \"CAMEL-MUG: ${random(20,60)} in stock at the supplier\"\n")
CALL = "        - to:\n            uri: direct:supplier\n"
def breaker(config):
    return ("        - circuitBreaker:\n" + config + "            steps:\n              - to:\n                  uri: direct:supplier\n"
            "            onFallback:\n              steps:\n                - setBody:\n                    expression:\n                      simple:\n                        expression: \"no answer, using last known stock\"\n")
R4J = ("            resilience4jConfiguration:\n              slidingWindowSize: 4\n              minimumNumberOfCalls: 4\n              failureRateThreshold: 50\n"
       "              waitDurationInOpenState: 5000\n              automaticTransitionFromOpenToHalfOpenEnabled: true\n              permittedNumberOfCallsInHalfOpenState: 1\n")
cbr_s1 = route("stock-check", TIMER_STOCK, CALL + log("Stock check ${header.CamelTimerCounter}: ${body}"), SUPPLIER_OK)
cbr_s2 = route("stock-check", TIMER_STOCK, CALL + log("Stock check ${header.CamelTimerCounter}: ${body}"), SUPPLIER_FAIL)
cbr_s3 = route("stock-check", TIMER_STOCK, breaker("") + log("Stock check ${header.CamelTimerCounter}: ${body}"), SUPPLIER_FAIL)
cbr_s4 = route("stock-check", TIMER_STOCK, breaker(R4J) + log("Stock check ${header.CamelTimerCounter} (breaker ${exchangeProperty.CamelCircuitBreakerState}): ${body}"), SUPPLIER_FAIL)
EXAMPLES.append({
    "name": "fail-well-circuit-breaker", "steps_dir": WEEKLY, "route_file": CBR, "props_file": "application.properties", "wait_seconds": 14,
    "initial": {CBR: cbr_s1, "application.properties": ""},
    "steps": [
        {"request": "Make the supplier route throw a java.net.ConnectException \"supplier unreachable\" when the timer counter (header CamelTimerCounter) is 4 to 12, and answer with the stock otherwise; expect nine stack traces in the log.",
         "check": {"file_regex": "throwException", "log_regex": "Stock check [1-3]: CAMEL-MUG", "errors_ok": True, "min_errors": 1},
         "reference": {CBR: cbr_s2}},
        {"request": "Wrap the call to direct:supplier in a circuitBreaker with an onFallback that sets the body to \"no answer, using last known stock\", so there are no more stack traces (the supplier is still called every time, the default window is 100 calls).",
         "check": {"file_regex": "circuitBreaker", "file_regex2": "onFallback", "log_regex": "no answer, using last known stock", "log_not_regex": "Failed delivery|ConnectException", "errors_ok": True},
         "reference": {CBR: cbr_s3}},
        {"request": "Add a resilience4jConfiguration with slidingWindowSize 4, minimumNumberOfCalls 4, failureRateThreshold 50, waitDurationInOpenState 5000, automaticTransitionFromOpenToHalfOpenEnabled true and permittedNumberOfCallsInHalfOpenState 1, and log the exchange property CamelCircuitBreakerState in the stock check line to watch the breaker open and close.",
         "check": {"file_regex": "resilience4jConfiguration", "log_regex": "Stock check \\d+.*(OPEN|HALF_OPEN)", "log_not_regex": "Failed delivery|ConnectException", "errors_ok": True},
         "reference": {CBR: cbr_s4}},
    ]})

# ---------------------------------------------------------------- connect-service/sql (Postgres as the example ships it, started with camel infra)
SQL = "sql.camel.yaml"
# the example's own datasource: what `camel infra run postgres` prints
SQL_PROPS = ("spring.datasource.url=jdbc:postgresql://localhost:5432/test\nspring.datasource.username=test\n"
             "spring.datasource.password=test\nspring.datasource.driverClassName=org.postgresql.Driver\n")
TIMER_SETUP = "      uri: timer\n      parameters:\n        timerName: setup\n        repeatCount: 1\n        delay: 0\n"
TIMER_REPORT = "      uri: timer\n      parameters:\n        timerName: report\n        delay: 5000\n        period: 10000\n"
FILE_ORDERS_SQL = FILE_ORDERS + "        initialDelay: 2000\n"
def sql_to(query, noop=False):
    return ("        - to:\n            uri: sql\n            parameters:\n              query: \"" + query + "\"\n" + ("              noop: true\n" if noop else ""))
# exactly as the example has it: no reset in the route. A reset here runs on every reload too, and then an UPDATE
# that fires before the file route's inserts is wiped -- which cost step 3 six of ten passes. The database is made
# fresh between passes instead, by recycling the infra service.
CREATE = sql_to("CREATE TABLE IF NOT EXISTS customers (id varchar(10) PRIMARY KEY, country varchar(2), orders integer)")
# the example's own insert, verbatim
MERGE = sql_to("INSERT INTO customers (id, country, orders) VALUES (:#${body[customer]}, :#${body[country]}, 1) "
               "ON CONFLICT (id) DO UPDATE SET orders = customers.orders + 1", noop=True)
REGISTERED = log("Customer ${body[customer]} from ${body[country]} registered with order ${body[orderId]}")
REPORT = (sql_to("SELECT id, country, orders FROM customers ORDER BY id") + log("${body.size()} customer(s) in the table")
          + "        - split:\n            expression:\n              simple:\n                expression: \"${body}\"\n            steps:\n"
          + log("  ${body[id]} (${body[country]}): ${body[orders]} order(s)", indent="              "))
sql_s1 = route("create-table", TIMER_SETUP, CREATE + log("Table customers is ready"))
sql_s3 = sql_s1 + "\n" + route("register-customers", FILE_ORDERS_SQL, UNMARSHAL + MERGE + REGISTERED)
sql_s4 = sql_s3 + "\n" + route("customer-report", TIMER_REPORT, REPORT)
FIX_COUNTRY = route("fix-country", "      uri: timer\n      parameters:\n        timerName: fix\n        repeatCount: 1\n        delay: 4000\n",
                    sql_to("UPDATE customers SET country = 'NL' WHERE id = 'C-207'") + log("Fixed country of C-207"))
EXAMPLES.append({
    "name": "connect-service-sql", "route_file": SQL, "props_file": "application.properties", "wait_seconds": 16,
    "seed": "connect-service-sql", "infra": ["postgres"],
    "initial": {SQL: sql_s1, "application.properties": SQL_PROPS},
    "steps": [
        {"request": "Add a route register-customers that reads the JSON files in the orders directory (file endpoint with noop true, sortBy file:name and initialDelay 2000), unmarshals each with Jackson, and registers the customer in the customers table with the sql component using named parameters from the body: a new customer gets a row (id from body[customer], country from body[country], orders 1), a customer that already has a row gets orders + 1; the orders directory is read again every time the routes reload, so this must not fail on a duplicate key. Keep the order as the body (noop true) and log \"Customer ${body[customer]} from ${body[country]} registered with order ${body[orderId]}\".",
         "check": {"file_regex": "CONFLICT|MERGE|doCatch", "log_regex": ["Customer C-482 from DK registered with order ORD-1001", "Customer C-134 from US registered with order ORD-1003"], "log_not_regex": "Syntax error|duplicate key value"},
         "reference": {SQL: sql_s3}},
        {"request": "Add a route customer-report from a timer (delay 5000, period 10000) that selects id, country and orders from customers ordered by id, logs \"${body.size()} customer(s) in the table\", and splits the list to log \"  ${body[id]} (${body[country]}): ${body[orders]} order(s)\" per row.",
         "check": {"file_regex": "split", "log_regex": ["3 customer\\(s\\) in the table", "C-482 \\(DK\\): \\d+ order\\(s\\)"]},
         "reference": {SQL: sql_s4}},
        {"request": "Customer C-207 lives in NL, not DE: correct that customer's row in the customers table so the next report line reads \"C-207 (NL)\". Leave the order file as it is.",
         "check": {"log_regex": "C-207 \\(NL\\): \\d+ order\\(s\\)", "files": {"orders/order-1002.json": "\"country\": \"DE\""}},
         "reference": {"fix-country.camel.yaml": FIX_COUNTRY}},
    ]})

# ================================================================ the six one-shot zero-pass examples, stepwise (2026-09-21)
# ---------------------------------------------------------------- transform/csv-to-json
CSV = "csv-to-json.camel.yaml"
FILE_INBOX_CSV = "      uri: file\n      parameters:\n        directoryName: inbox\n        noop: true\n        include: \".*\\\\.csv\"\n"
UNMARSHAL_CSV = "        - unmarshal:\n            csv:\n              useMaps: true\n              captureHeaderRecord: true\n"
def split_body(inner):
    return "        - split:\n            expression:\n              simple:\n                expression: \"${body}\"\n            steps:\n" + inner
I = "              "
CSV_HDR = I + "- setVariable:\n" + I + "    name: invoiceId\n" + I + "    expression:\n" + I + "      simple:\n" + I + "        expression: \"${body[invoiceId]}\"\n"
MARSHAL_JSON_IN = I + "- marshal:\n" + I + "    json:\n" + I + "      library: Jackson\n"
TO_OUTBOX = I + "- to:\n" + I + "    uri: file\n" + I + "    parameters:\n" + I + "      directoryName: outbox\n" + I + "      fileName: \"${variable.invoiceId}.json\"\n"
csv_s1 = route("csv-to-json", FILE_INBOX_CSV, log("Invoices as text:\\n${body}"))
csv_s2 = route("csv-to-json", FILE_INBOX_CSV, UNMARSHAL_CSV + log("Invoices as a list of maps: ${body}"))
csv_s3 = route("csv-to-json", FILE_INBOX_CSV, UNMARSHAL_CSV + split_body(log("Invoice ${body[invoiceId]}: ${body}", I)))
csv_s4 = route("csv-to-json", FILE_INBOX_CSV, UNMARSHAL_CSV + split_body(CSV_HDR + MARSHAL_JSON_IN + log("Invoice ${variable.invoiceId}: ${body}", I)))
csv_s5 = route("csv-to-json", FILE_INBOX_CSV, UNMARSHAL_CSV + split_body(CSV_HDR + MARSHAL_JSON_IN + log("Invoice ${variable.invoiceId}: ${body}", I) + TO_OUTBOX))
EXAMPLES.append({
    "name": "transform-csv-to-json", "steps_dir": WEEKLY, "route_file": CSV, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "transform-csv-to-json",
    "initial": {CSV: csv_s1, "application.properties": DATA_DIR + "inbox,outbox\n"},
    "steps": [
        {"request": "Unmarshal the CSV with the csv data format so the body becomes a list of maps keyed by the header row (useMaps and captureHeaderRecord), and log \"Invoices as a list of maps: ${body}\".",
         "check": {"file_regex": "csv", "log_regex": "Invoices as a list of maps: \\[\\{invoiceId=INV-2001"},
         "reference": {CSV: csv_s2}},
        {"request": "Split the list over ${body} and inside the split log \"Invoice ${body[invoiceId]}: ${body}\" for each invoice.",
         "check": {"file_regex": "split", "log_regex": ["Invoice INV-2001: \\{invoiceId=INV-2001", "Invoice INV-2003: \\{invoiceId=INV-2003"]},
         "reference": {CSV: csv_s3}},
        {"request": "Inside the split, keep the invoice id in a variable invoiceId, then marshal the invoice to JSON with Jackson and log \"Invoice ${variable.invoiceId}: ${body}\" so each line shows the JSON.",
         "check": {"file_regex": "marshal", "log_regex": "Invoice INV-2002: \\{\"invoiceId\":\"INV-2002\",\"orderId\":\"ORD-1002\""},
         "reference": {CSV: csv_s4}},
        {"request": "Write each JSON invoice to the outbox directory as a file named after the invoice id, INV-2001.json and so on.",
         # the files are the work of the step. The log line is step 3's, and the request does not ask to keep it: 7 runs
         # (r18 to r27l) replaced it with the to:, wrote the right files with no errors, and failed on the log alone
         "check": {"file_regex": "outbox", "files": {"outbox/INV-2001.json": "\"invoiceId\":\"INV-2001\"", "outbox/INV-2003.json": "INV-2003"}},
         "reference": {CSV: csv_s5}},
    ]})

# ---------------------------------------------------------------- transform/data-mapping
DM = "data-mapping.camel.yaml"
TIMER_ONCE = "      uri: timer\n      parameters:\n        timerName: order\n        repeatCount: 1\n"
def set_body(kind, expr):
    return "        - setBody:\n            expression:\n              " + kind + ":\n                expression: " + expr + "\n"
BODY_ORDER = set_body("constant", "\"resource:file:order.json\"")
MARSHAL_JSON = "        - marshal:\n            json:\n              library: Jackson\n"
GROOVY_INLINE = "        - setBody:\n            expression:\n              groovy:\n                expression: \"[shipmentRef: body.orderId]\"\n"
GROOVY_FILE = set_body("groovy", "\"resource:file:shipment-mapping.groovy\"")
MAPPING_V1 = "def order = body\n[shipmentRef: order.orderId]\n"
MAPPING_V2 = """def order = body
[
    shipmentRef : order.orderId,
    recipient   : [customerNo: order.customer, countryCode: order.country],
    parcels     : order.lines.collect { line -> [article: line.sku, pieces: line.qty] },
    totalPieces : order.lines.sum { line -> line.qty }
]
"""
dm_s1 = route("data-mapping", TIMER_ONCE, BODY_ORDER + UNMARSHAL + log("Order ${body[orderId]} read"))
dm_s2 = route("data-mapping", TIMER_ONCE, BODY_ORDER + UNMARSHAL + GROOVY_INLINE + log("Shipment: ${body}"))
dm_s3 = route("data-mapping", TIMER_ONCE, BODY_ORDER + UNMARSHAL + GROOVY_FILE + log("Shipment: ${body}"))
dm_s5 = route("data-mapping", TIMER_ONCE, BODY_ORDER + UNMARSHAL + GROOVY_FILE + MARSHAL_JSON + log("Shipment for the courier: ${body}"))
EXAMPLES.append({
    "name": "transform-data-mapping", "route_file": DM, "props_file": "application.properties", "wait_seconds": 8,
    # the seed has the finished script: step 2 asks for it to be written, and its file check would pass before the
    # model acts (r17-r19: 14 of 18 failures reused it instead)
    "seed": "transform-data-mapping", "exclude_seeds": ["shipment-mapping.groovy"],
    "initial": {DM: dm_s1, "application.properties": ""},
    "steps": [
        {"request": "After the unmarshal, set the body with an inline groovy expression that returns the map [shipmentRef: body.orderId], and log \"Shipment: ${body}\".",
         "check": {"file_regex": "groovy", "log_regex": "Shipment: \\{shipmentRef=ORD-1001\\}"},
         "reference": {DM: dm_s2}},
        {"request": "Move the groovy expression into a script file shipment-mapping.groovy next to the route (the last expression of the script is the new body) and load it from the route with resource:file:shipment-mapping.groovy.",
         "check": {"file_regex": "resource:(file|classpath):shipment-mapping\\.groovy", "files": {"shipment-mapping.groovy": "shipmentRef"}, "log_regex": "Shipment: \\{shipmentRef=ORD-1001\\}"},
         "reference": {DM: dm_s3, "shipment-mapping.groovy": MAPPING_V1}},
        {"request": "Grow the shipment map in the script: a recipient map with customerNo from the customer and countryCode from the country, parcels built from the lines with collect as maps of article (the sku) and pieces (the qty), and totalPieces as the sum of the qty over the lines.",
         "check": {"files": {"shipment-mapping.groovy": "collect"}, "log_regex": ["recipient=\\{customerNo=C-482, countryCode=DK\\}", "parcels=\\[\\{article=CAMEL-TSHIRT, pieces=2\\}, \\{article=CAMEL-MUG, pieces=1\\}\\]", "totalPieces=3"]},
         "reference": {"shipment-mapping.groovy": MAPPING_V2}},
        {"request": "Marshal the shipment map to JSON with Jackson and log it as \"Shipment for the courier: ${body}\".",
         "check": {"file_regex": "marshal", "log_regex": ["Shipment for the courier: \\{\"shipmentRef\":\"ORD-1001\"", "\"totalPieces\":3", "\"parcels\":\\[\\{\"article\":\"CAMEL-TSHIRT\",\"pieces\":2\\}"]},
         "reference": {DM: dm_s5}},
    ]})

# ---------------------------------------------------------------- transform/groovy
GR = "groovy.camel.yaml"
TIMER_ORDERS_ONCE = "      uri: timer\n      parameters:\n        timerName: orders\n        repeatCount: 1\n"
TIMER_ORDERS_TWICE = "      uri: timer\n      parameters:\n        timerName: orders\n        repeatCount: 2\n        includeMetadata: true\n"
BODY_ORDER_JSON = set_body("constant", "\"resource:file:order.json\"")
BODY_ORDER_PICK = set_body("simple", "\"resource:file:${exchangeProperty.CamelTimerCounter == 1 ? 'order.json' : 'order-bad-email.json'}\"")
def choice_groovy(expr_lines):
    return ("        - choice:\n            when:\n              - expression:\n                  groovy:\n                    expression: " + expr_lines + "\n"
            "                steps:\n                  - log:\n                      message: \"Order ${body[orderId]} accepted: ${body[email]} is a valid address\"\n"
            "            otherwise:\n              steps:\n                - log:\n                    message: \"Order ${body[orderId]} rejected: ${body[email]} is not an email address\"\n")
CHOICE_CONTAINS = choice_groovy("\"body.email.contains('@')\"")
CHOICE_VALIDATOR = choice_groovy("|-\n                      import org.apache.commons.validator.routines.EmailValidator\n                      EmailValidator.getInstance().isValid(body.email)")
GR_PROPS = "camel.jbang.dependencies=commons-validator:commons-validator:1.10.1\n"
gr_s1 = route("groovy", TIMER_ORDERS_ONCE, BODY_ORDER_JSON + UNMARSHAL + log("Order ${body[orderId]} from ${body[email]}"))
gr_s2 = route("groovy", TIMER_ORDERS_ONCE, BODY_ORDER_JSON + UNMARSHAL + CHOICE_CONTAINS)
gr_s3 = route("groovy", TIMER_ORDERS_ONCE, BODY_ORDER_JSON + UNMARSHAL + CHOICE_VALIDATOR)
gr_s4 = route("groovy", TIMER_ORDERS_TWICE, BODY_ORDER_PICK + UNMARSHAL + CHOICE_VALIDATOR)
EXAMPLES.append({
    "name": "transform-groovy", "route_file": GR, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "transform-groovy",
    "initial": {GR: gr_s1, "application.properties": ""},
    "steps": [
        {"request": "Replace the log by a choice: when a groovy expression body.email.contains('@') is true log \"Order ${body[orderId]} accepted: ${body[email]} is a valid address\", otherwise log \"Order ${body[orderId]} rejected: ${body[email]} is not an email address\".",
         "check": {"file_regex": "choice", "file_regex2": "groovy", "log_regex": "Order ORD-1001 accepted: anna@example.com is a valid address"},
         "reference": {GR: gr_s2}},
        {"request": "Check the address with Apache Commons Validator instead: the groovy expression imports org.apache.commons.validator.routines.EmailValidator and returns EmailValidator.getInstance().isValid(body.email); declare the library commons-validator:commons-validator:1.10.1 in application.properties with the camel.jbang.dependencies key so the Camel CLI downloads it. A new dependency needs a restart of the integration; it is restarted after your change.",
         "check": {"file_regex": "EmailValidator", "props_regex": "camel\\.jbang\\.dependencies\\s*=.*commons-validator:commons-validator:1\\.10\\.1", "log_regex": "Order ORD-1001 accepted: anna@example.com is a valid address"},
         "restart": True,
         "reference": {GR: gr_s3, "application.properties": GR_PROPS}},
        {"request": "Let the timer fire twice with includeMetadata true, and pick the file by the counter: order.json on the first fire and order-bad-email.json on the second (the exchange property CamelTimerCounter in a simple expression), so the second order is rejected.",
         "check": {"file_regex": "CamelTimerCounter", "log_regex": ["Order ORD-1001 accepted: anna@example.com is a valid address", "Order ORD-1002 rejected: not-an-address is not an email address"]},
         "reference": {GR: gr_s4}},
    ]})

# ---------------------------------------------------------------- route/aggregator
AG = "aggregator.camel.yaml"
AG_HDR = "        - setVariable:\n            name: orderId\n            expression:\n              simple:\n                expression: \"${body[orderId]}\"\n"
TO_SHIPMENT = I + "- to:\n" + I + "    uri: direct\n" + I + "    parameters:\n" + I + "      name: shipment\n"
DIRECT_SHIPMENT = "      uri: direct\n      parameters:\n        name: shipment\n"
def aggregate(completion, inner):
    return ("        - aggregate:\n            aggregationStrategy: \"#class:org.apache.camel.processor.aggregate.GroupedBodyAggregationStrategy\"\n"
            "            correlationExpression:\n              simple:\n                expression: \"${variable.orderId}\"\n" + completion + "            steps:\n" + inner)
COMPLETION_SIZE = "            completionSize: 2\n"
COMPLETION_EXPR = "            completionSizeExpression:\n              simple:\n                expression: \"${header.CamelSplitSize}\"\n"
picked = route("picked-lines", FILE_ORDERS, UNMARSHAL + AG_HDR + split(log("Picked ${body[qty]} x ${body[sku]} for ${variable.orderId}", I) + TO_SHIPMENT))
ag_s1 = route("picked-lines", FILE_ORDERS, UNMARSHAL + AG_HDR + split(log("Picked ${body[qty]} x ${body[sku]} for ${variable.orderId}", I)))
ag_s2 = picked + route("aggregator", DIRECT_SHIPMENT, aggregate(COMPLETION_SIZE, log("Shipment for ${variable.orderId} complete: ${body}", I)))
ag_s3 = picked + route("aggregator", DIRECT_SHIPMENT, aggregate(COMPLETION_EXPR, log("Shipment for ${variable.orderId} complete: ${body}", I)))
ag_s4 = picked + route("aggregator", DIRECT_SHIPMENT, aggregate(COMPLETION_EXPR, MARSHAL_JSON_IN + log("Shipment for ${variable.orderId} complete: ${body}", I)))
EXAMPLES.append({
    "name": "route-aggregator", "route_file": AG, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "route-aggregator",
    "initial": {AG: ag_s1, "application.properties": ""},
    "steps": [
        {"request": "After the log inside the split, send each picked line to direct:shipment, and add a route aggregator from direct:shipment with an aggregate that correlates on ${variable.orderId}, completes at a fixed completionSize of 2, uses the aggregation strategy #class:org.apache.camel.processor.aggregate.GroupedBodyAggregationStrategy, and logs \"Shipment for ${variable.orderId} complete: ${body}\" when a shipment completes.",
         "check": {"file_regex": "aggregate", "file_regex2": "GroupedBodyAggregationStrategy", "log_regex": "Shipment for ORD-1001 complete", "log_not_regex": "Shipment for ORD-1002 complete"},
         "reference": {AG: ag_s2}},
        {"request": "Replace the fixed completionSize by a completionSizeExpression that takes the number of lines of the order from the header CamelSplitSize, so every order completes with all its lines.",
         "check": {"file_regex": "completionSizeExpression", "log_regex": ["Shipment for ORD-1002 complete", "Shipment for ORD-1003 complete"]},
         "reference": {AG: ag_s3}},
        {"request": "Marshal the completed shipment to JSON with Jackson before the log so the log line shows the lines as JSON.",
         "check": {"file_regex": "marshal", "log_regex": "Shipment for ORD-1002 complete: \\[\\{\"sku\":\"CAMEL-MUG\",\"qty\":3"},
         "reference": {AG: ag_s4}},
    ]})

# ---------------------------------------------------------------- fail-well/error-handling
EH = "error-handling.camel.yaml"
CHECKOUT = route("checkout", FILE_ORDERS, UNMARSHAL + "        - to:\n            uri: direct:charge\n" + log("Payment for ${body[orderId]} charged, ${body[lines].size()} line(s) to the warehouse"))
def when_throw(cond, exc, msg):
    return ("              - expression:\n                  simple:\n                    expression: \"" + cond + "\"\n                steps:\n"
            "                  - throwException:\n                      exceptionType: " + exc + "\n                      message: \"" + msg + "\"\n")
DECLINED = when_throw("${body[orderId]} == 'ORD-1003'", "java.lang.IllegalStateException", "card declined")
FLAKY = when_throw("${body[orderId]} == 'ORD-1002' && ${header.CamelRedeliveryCounter} != 2", "java.net.ConnectException", "payment provider did not answer")
def provider(extra_when, no_eh):
    return ("- route:\n    id: payment-provider\n" + ("    errorHandler:\n      noErrorHandler: {}\n" if no_eh else "")
            + "    from:\n      uri: direct:charge\n      steps:\n        - choice:\n            when:\n" + extra_when)
DLC = ("- errorHandler:\n    deadLetterChannel:\n      deadLetterUri: direct:parked\n      redeliveryPolicy:\n        maximumRedeliveries: 2\n"
       "        redeliveryDelay: 1000\n        retryAttemptedLogLevel: WARN\n\n")
PARKED = route("parked", "      uri: direct:parked\n", log("Order ${body[orderId]} parked for manual review: ${exception.message}"))
ON_DECLINED = ("- onException:\n    exception:\n      - java.lang.IllegalStateException\n    redeliveryPolicy:\n      maximumRedeliveries: 0\n"
               "    handled:\n      constant:\n        expression: \"true\"\n    steps:\n      - log:\n          message: \"Payment for ${body[orderId]} declined: ${exception.message}\"\n"
               "      - to:\n          uri: direct:parked\n\n")
eh_s1 = CHECKOUT + "\n" + provider(DECLINED, False)
eh_s2 = DLC + CHECKOUT + "\n" + provider(DECLINED, False) + "\n" + PARKED
eh_s3 = DLC + CHECKOUT + "\n" + provider(FLAKY + DECLINED, True) + "\n" + PARKED
eh_s4 = DLC + ON_DECLINED + CHECKOUT + "\n" + provider(FLAKY + DECLINED, True) + "\n" + PARKED
EXAMPLES.append({
    "name": "fail-well-error-handling", "route_file": EH, "props_file": "application.properties", "wait_seconds": 12,
    "seed": "fail-well-error-handling",
    "initial": {EH: eh_s1, "application.properties": DATA_DIR + "orders,parked\n"},
    "steps": [
        {"request": "Add a top-level errorHandler with a deadLetterChannel to direct:parked (maximumRedeliveries 2, redeliveryDelay 1000, retryAttemptedLogLevel WARN) and a route parked from direct:parked that logs \"Order ${body[orderId]} parked for manual review: ${exception.message}\", so the declined order is parked after the retries instead of dropped with a stack trace.",
         "check": {"file_regex": "deadLetterChannel", "log_regex": ["Order ORD-1003 parked for manual review: card declined", "Payment for ORD-1001 charged, 2 line\\(s\\)"], "errors_ok": True},
         "reference": {EH: eh_s2}},
        {"request": "Give the payment-provider route a noErrorHandler so its failures reach the caller, and make it throw a java.net.ConnectException \"payment provider did not answer\" for ORD-1002 unless the header CamelRedeliveryCounter is 2: the caller retries twice with a warning each time, then the order is charged.",
         "check": {"file_regex": "noErrorHandler", "file_regex2": "ConnectException", "log_regex": ["Payment for ORD-1002 charged, 1 line\\(s\\)", "Order ORD-1003 parked for manual review: card declined"], "errors_ok": True},
         "reference": {EH: eh_s3}},
        {"request": "A declined card is final: add a top-level onException for java.lang.IllegalStateException with maximumRedeliveries 0 and handled true that logs \"Payment for ${body[orderId]} declined: ${exception.message}\" and sends the order to direct:parked at once.",
         "check": {"file_regex": "onException", "log_regex": ["Payment for ORD-1003 declined: card declined", "Order ORD-1003 parked for manual review: card declined", "Payment for ORD-1002 charged"], "errors_ok": True},
         "reference": {EH: eh_s4}},
    ]})

# ---------------------------------------------------------------- connect/file-processing
FP = "file-processing.camel.yaml"
MONTH = datetime.date.today().strftime("%Y-%m")
COURIER = route("courier", "      uri: file\n      parameters:\n        directoryName: samples\n        noop: true\n        sortBy: \"file:name\"\n", "        - to:\n            uri: file\n            parameters:\n              directoryName: inbox\n")
def inbox(extra):
    return "      uri: file\n      parameters:\n        directoryName: inbox\n" + extra + "        sortBy: \"file:name\"\n"
INBOX_ALL = inbox("")
INBOX_JSON = inbox("        include: \".*\\\\.json\"\n        move: done\n")
INBOX_JSON_FAILED = inbox("        include: \".*\\\\.json\"\n        move: done\n        moveFailed: failed\n")
VALIDATE = "        - validate:\n            expression:\n              simple:\n                expression: \"${body[amount]} > 0\"\n"
INVOICE_LOG = log("Invoice ${body[invoiceId]} for ${body[orderId]}: ${body[amount]} EUR")
ARCHIVE_LOG = log("Invoice ${body[invoiceId]} for ${body[orderId]}: ${body[amount]} EUR, archived as ${date:now:yyyy-MM}/${file:name}")
TO_ARCHIVE = "        - to:\n            uri: file\n            parameters:\n              directoryName: archive\n              fileName: \"${date:now:yyyy-MM}/${file:name}\"\n"
ON_INVALID = ("- onException:\n    exception:\n      - org.apache.camel.support.processor.PredicateValidationException\n    redeliveryPolicy:\n      logStackTrace: false\n"
              "      logExhaustedMessageHistory: false\n    steps:\n      - log:\n          loggingLevel: WARN\n          message: \"Invoice ${file:name} rejected: ${exception.message}\"\n\n")
fp_s1 = COURIER + "\n" + route("invoices", INBOX_ALL, log("Received ${file:name}"))
fp_s2 = COURIER + "\n" + route("invoices", INBOX_JSON, log("Received ${file:name}"))
fp_s3 = COURIER + "\n" + route("invoices", INBOX_JSON, UNMARSHAL + INVOICE_LOG)
fp_s4 = ON_INVALID + COURIER + "\n" + route("invoices", INBOX_JSON_FAILED, UNMARSHAL + VALIDATE + INVOICE_LOG)
fp_s5 = ON_INVALID + COURIER + "\n" + route("invoices", INBOX_JSON_FAILED, UNMARSHAL + VALIDATE + ARCHIVE_LOG + MARSHAL_JSON + TO_ARCHIVE)
EXAMPLES.append({
    "name": "connect-file-processing", "route_file": FP, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "connect-file-processing",
    "initial": {FP: fp_s1, "application.properties": DATA_DIR + "samples,inbox,archive\n"},
    "steps": [
        {"request": "The invoices route must only take the JSON files: include .*\\.json, and move each processed file to the done directory instead of the default .camel directory. The driver's note note-2005.txt must stay untouched in inbox.",
         "check": {"file_regex": "move: [\"']?done", "file_regex2": "include", "log_regex": "Received invoice-2004.json", "log_not_regex": "Received note-2005", "files": {"inbox/note-2005.txt": "Handwritten note", "done/invoice-2001.json": "INV-2001"}},
         "reference": {FP: fp_s2}},
        {"request": "Unmarshal each invoice from JSON with Jackson and log \"Invoice ${body[invoiceId]} for ${body[orderId]}: ${body[amount]} EUR\" instead of the file name.",
         "check": {"file_regex": "unmarshal", "log_regex": ["Invoice INV-2001 for ORD-1001: 49.4 EUR", "Invoice INV-2003 for ORD-1003: -5.0 EUR"]},
         "reference": {FP: fp_s3}},
        {"request": "Reject a bad invoice: add a validate step with the simple predicate ${body[amount]} > 0 before the log, moveFailed failed so a rejected file goes to the failed directory, and a top-level onException for org.apache.camel.support.processor.PredicateValidationException whose redelivery policy has logStackTrace false and logExhaustedMessageHistory false and that logs at WARN \"Invoice ${file:name} rejected: ${exception.message}\".",
         "check": {"file_regex": "validate", "file_regex2": "moveFailed", "log_regex": "Invoice INV-2004 for ORD-1003: 53.45 EUR", "log_not_regex": "Invoice INV-2003 for", "files": {"failed/invoice-2003.json": "INV-2003"}, "errors_ok": True},
         "reference": {FP: fp_s4}},
        {"request": "Archive each valid invoice: after the validate, extend the log line with \", archived as ${date:now:yyyy-MM}/${file:name}\", marshal the invoice back to JSON with Jackson, and write it to the archive directory under a subdirectory of the current month with the original file name (fileName ${date:now:yyyy-MM}/${file:name}).",
         "check": {"file_regex": "archive", "log_regex": "Invoice INV-2001 for ORD-1001: 49.4 EUR, archived as \\d{4}-\\d{2}/invoice-2001.json", "files": {"archive/" + MONTH + "/invoice-2002.json": "INV-2002"}, "errors_ok": True},
         "reference": {FP: fp_s5}},
    ]})

# ================================================================ the HTTP rungs (CAMEL-24886), stepwise
PORT_PROPS = "camel.server.port=8080\n"
def const(expr):
    return "        - setBody:\n            expression:\n              constant:\n                expression: " + expr + "\n"
def set_header(name, kind, expr, ind="        "):
    return (ind + "- setHeader:\n" + ind + "    name: " + name + "\n" + ind + "    expression:\n" + ind + "      " + kind + ":\n"
            + ind + "        expression: " + expr + "\n")
CT_JSON = set_header("Content-Type", "constant", "application/json")
DIRECT = lambda n: "      uri: direct\n      parameters:\n        name: " + n + "\n"
GROOVY_SKU = ("        - unmarshal:\n            json:\n              library: Jackson\n"
              "        - setBody:\n            expression:\n              groovy:\n                expression: \"body.find { it.sku == headers.sku }\"\n")
NOT_FOUND = ("        - choice:\n            when:\n              - expression:\n                  simple:\n                    expression: \"${body} == null\"\n"
             "                steps:\n" + set_header("CamelHttpResponseCode", "constant", "\"404\"", "                  ")
             + "                  - setBody:\n                      expression:\n                        simple:\n                          expression: '{\"error\": \"unknown sku ${header.sku}\"}'\n"
             "            otherwise:\n              steps:\n"
             "                - marshal:\n                    json:\n                      library: Jackson\n")
FIRST_ITEM = ("        - marshal:\n            json:\n              library: Jackson\n")

# ---------------------------------------------------------------- connect/stock-api (a server: the checks are the README's curl)
SA = "stock-api.camel.yaml"
REST_ALL = "- rest:\n    path: /stock\n    get:\n      - to:\n          uri: direct:all-stock\n"
REST_BOTH = "- rest:\n    path: /stock\n    get:\n      - to:\n          uri: direct:all-stock\n      - path: \"/{sku}\"\n        to:\n          uri: direct:one-sku\n"
ALL_STOCK = route("all-stock", DIRECT("all-stock"), const("resource:file:stock.json") + CT_JSON)
sa_s1 = REST_ALL + "\n" + ALL_STOCK
sa_s2 = REST_BOTH + "\n" + ALL_STOCK + "\n" + route("one-sku", DIRECT("one-sku"), log("Stock asked for ${header.sku}") + const("resource:file:stock.json") + CT_JSON)
sa_s3 = REST_BOTH + "\n" + ALL_STOCK + "\n" + route("one-sku", DIRECT("one-sku"), log("Stock asked for ${header.sku}") + const("resource:file:stock.json") + GROOVY_SKU + FIRST_ITEM + CT_JSON)
sa_s4 = REST_BOTH + "\n" + ALL_STOCK + "\n" + route("one-sku", DIRECT("one-sku"), log("Stock asked for ${header.sku}") + const("resource:file:stock.json") + GROOVY_SKU + NOT_FOUND + CT_JSON)
GET = lambda path, status=200, rx=None: {"method": "GET", "url": "http://localhost:8080" + path, "expect_status": status, **({"body_regex": rx} if rx else {})}
EXAMPLES.append({
    "name": "connect-stock-api", "steps_dir": WEEKLY, "route_file": SA, "props_file": "application.properties", "wait_seconds": 4,
    "seed": "connect-stock-api",
    "initial": {SA: sa_s1, "application.properties": PORT_PROPS},
    "steps": [
        {"request": "Add a second operation to the rest: GET /stock/{sku}, routed to direct:one-sku, and a route one-sku that logs \"Stock asked for ${header.sku}\" (the path parameter arrives as a header) and for now answers with the whole stock file like all-stock does.",
         "check": {"file_regex": "\\{sku\\}", "log_regex": "Stock asked for CAMEL-MUG", "probes": [GET("/stock/CAMEL-MUG", 200, "CAMEL-MUG")]},
         "reference": {SA: sa_s2}},
        {"request": "In one-sku, keep loading the stock file into the body as now, then unmarshal the body with Jackson and pick the SKU with the Groovy expression body.find { it.sku == headers.sku } (the item as a map, or null), answer with the item marshalled to JSON with Jackson, Content-Type application/json.",
         "check": {"file_regex": "groovy", "probes": [GET("/stock/CAMEL-MUG", 200, "\"sku\":\"CAMEL-MUG\",\"qty\":42")]},
         "reference": {SA: sa_s3}},
        {"request": "When the SKU is unknown (the Groovy expression gives null) answer with HTTP status 404 (the header CamelHttpResponseCode) and the body {\"error\": \"unknown sku ${header.sku}\"}; a known SKU still answers as before.",
         "check": {"file_regex": "404", "probes": [GET("/stock/CAMEL-SOCKS", 404, "unknown sku CAMEL-SOCKS"), GET("/stock/CAMEL-MUG", 200, "\"qty\":42")]},
         "reference": {SA: sa_s4}},
    ]})

# ---------------------------------------------------------------- connect/http-client (the stock service is in the same app)
HC = "http-client.camel.yaml"
REST_ONE = "- rest:\n    path: /stock\n    get:\n      - path: \"/{sku}\"\n        to:\n          uri: direct:one-sku\n"
STOCK_SERVICE = route("stock-service", DIRECT("one-sku"), const("resource:file:stock.json") + GROOVY_SKU + NOT_FOUND + CT_JSON)
SERVER = REST_ONE + "\n" + STOCK_SERVICE + "\n"
def set_var(name, expr, ind="        "):
    return ind + "- setVariable:\n" + ind + "    name: " + name + "\n" + ind + "    expression:\n" + ind + "      simple:\n" + ind + "        expression: \"" + expr + "\"\n"
NULL_BODY = I + "- setBody:\n" + I + "    expression:\n" + I + "      simple:\n" + I + "        expression: \"${null}\"\n"
UNMARSHAL_IN = I + "- unmarshal:\n" + I + "    json:\n" + I + "      library: Jackson\n"
TO_FIXED = I + "- to:\n" + I + "    uri: \"http://localhost:8080/stock/CAMEL-MUG\"\n"
TOD_SKU = I + "- toD:\n" + I + "    uri: \"http://localhost:8080/stock/${variable.sku}\"\n"
TOD_SKU_NOFAIL = I + "- toD:\n" + I + "    uri: \"http://localhost:8080/stock/${variable.sku}?throwExceptionOnFailure=false\"\n"
PROPS_LINE = set_var("sku", "${body[sku]}", I) + set_var("needed", "${body[qty]}", I)
STOCK_CHOICE = (I + "- choice:\n" + I + "    when:\n" + I + "      - expression:\n" + I + "          simple:\n" + I + "            expression: \"${header.CamelHttpResponseCode} != 200\"\n"
                + I + "        steps:\n" + log("${variable.orderId}: ${body[error]} (HTTP ${header.CamelHttpResponseCode})", I + "          ")
                + I + "      - expression:\n" + I + "          simple:\n" + I + "            expression: \"${body[qty]} >= ${variable.needed}\"\n"
                + I + "        steps:\n" + log("${variable.orderId}: ${variable.sku} x ${variable.needed}, ${body[qty]} in stock, ok", I + "          ")
                + I + "    otherwise:\n" + I + "      steps:\n" + log("${variable.orderId}: ${variable.sku} x ${variable.needed}, only ${body[qty]} in stock, back-order", I + "        "))
hc_s1 = SERVER + route("check-stock", FILE_ORDERS, UNMARSHAL + log("Order ${body[orderId]} with ${body[lines].size()} line(s)"))
hc_s2 = SERVER + route("check-stock", FILE_ORDERS, UNMARSHAL + split(NULL_BODY + TO_FIXED + log("Stock answer: ${body}", I)))
hc_s3 = SERVER + route("check-stock", FILE_ORDERS, UNMARSHAL + set_var("orderId", "${body[orderId]}") + split(PROPS_LINE + NULL_BODY + TOD_SKU + UNMARSHAL_IN + log("${variable.orderId}: ${variable.sku} x ${variable.needed}, ${body[qty]} in stock", I)))
hc_s4 = SERVER + route("check-stock", FILE_ORDERS, UNMARSHAL + set_var("orderId", "${body[orderId]}") + split(PROPS_LINE + NULL_BODY + TOD_SKU_NOFAIL + UNMARSHAL_IN + STOCK_CHOICE))
EXAMPLES.append({
    "name": "connect-http-client", "route_file": HC, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "connect-http-client",
    "initial": {HC: hc_s1, "application.properties": PORT_PROPS},
    "steps": [
        {"request": "Split the order over its lines (${body[lines]}) and for each line call the stock service over HTTP with a GET on http://localhost:8080/stock/CAMEL-MUG (a fixed SKU for now; set the body to null first, a GET sends no body) and log the response as \"Stock answer: ${body}\".",
         # Camel takes http:localhost:8080/... too, without the // (r27l-3: the log was right, and only this check failed)
         "check": {"file_regex": "http:(//)?localhost:8080/stock\\b", "log_regex": "Stock answer: \\{\"sku\":\"CAMEL-MUG\",\"qty\":42\\}"},
         "reference": {HC: hc_s2}},
        {"request": "Call the stock service for the line's own SKU: keep the order id, the line's sku and its qty in variables orderId, sku and needed before the call (headers would travel on the HTTP request), build the URI per line with toD as http://localhost:8080/stock/${variable.sku}, unmarshal the JSON answer and log \"${variable.orderId}: ${variable.sku} x ${variable.needed}, ${body[qty]} in stock\".",
         "check": {"file_regex": "toD", "log_regex": ["ORD-1001: CAMEL-TSHIRT x 2, 120 in stock", "ORD-1003: CAMEL-CAP x 1, 0 in stock"]},
         "reference": {HC: hc_s3}},
        {"request": "Decide per line: add throwExceptionOnFailure=false to the HTTP call so a 404 does not throw, then a choice: when the header CamelHttpResponseCode is not 200 log \"${variable.orderId}: ${body[error]} (HTTP ${header.CamelHttpResponseCode})\", when ${body[qty]} >= ${variable.needed} log \"${variable.orderId}: ${variable.sku} x ${variable.needed}, ${body[qty]} in stock, ok\", otherwise log \"${variable.orderId}: ${variable.sku} x ${variable.needed}, only ${body[qty]} in stock, back-order\".",
         "check": {"file_regex": "throwExceptionOnFailure[=:] *[\"']?false", "log_regex": ["ORD-1001: CAMEL-TSHIRT x 2, 120 in stock, ok", "ORD-1003: CAMEL-CAP x 1, only 0 in stock, back-order"]},
         "reference": {HC: hc_s4}},
    ]})

# ---------------------------------------------------------------- contracts/openapi-server (contract first; the checks are the README's curl)
OS = "openapi-server.camel.yaml"
import copy
FULL_CONTRACT = json.load(open(os.path.join(SEEDS, "_peer-openapi-server", "stock-api.json")))
def contract(paths):
    c = copy.deepcopy(FULL_CONTRACT)
    c["paths"] = {k: v for k, v in c["paths"].items() if k in paths}
    return json.dumps(c, indent=2) + "\n"
CONTRACT_V1 = contract(["/stock"])
CONTRACT_V2 = contract(["/stock", "/stock/{sku}"])
CONTRACT_V3 = contract(["/stock", "/stock/{sku}", "/stock/{sku}/reserve"])
REST_OPENAPI = "- restConfiguration:\n    apiContextPath: openapi\n\n- rest:\n    openApi:\n      specification: stock-api.json\n\n"
REST_OPENAPI_VALIDATED = "- restConfiguration:\n    clientRequestValidation: true\n    apiContextPath: openapi\n\n- rest:\n    openApi:\n      specification: stock-api.json\n\n"
LIST_STOCK = route("listStock", DIRECT("listStock"), const("resource:file:stock.json"))
LOOKUP = route("lookup", DIRECT("lookup"), const("resource:file:stock.json") + GROOVY_SKU)
NULL_404 = ("        - choice:\n            when:\n              - expression:\n                  simple:\n                    expression: \"${body} == null\"\n"
            "                steps:\n" + set_header("CamelHttpResponseCode", "constant", "\"404\"", "                  ")
            + "                  - setBody:\n                      expression:\n                        simple:\n                          expression: '{\"error\": \"unknown sku ${header.sku}\"}'\n"
            "            otherwise:\n              steps:\n                - marshal:\n                    json:\n                      library: Jackson\n")
GET_STOCK = route("getStock", DIRECT("getStock"), "        - to:\n            uri: direct:lookup\n" + NULL_404)
RESERVE_BODY = ("        - setBody:\n            expression:\n              simple:\n                expression: '{\"sku\": \"${header.sku}\", \"reserved\": ${variable.reservation[qty]}, \"remaining\": ${body[qty]}}'\n")
def reserve_route(validate, conflict):
    steps = UNMARSHAL
    if validate:
        steps += "        - validate:\n            expression:\n              simple:\n                expression: \"${body[orderId]} != null && ${body[qty]} > 0\"\n"
    steps += set_var("reservation", "${body}") + "        - to:\n            uri: direct:lookup\n"
    steps += ("        - choice:\n            when:\n              - expression:\n                  simple:\n                    expression: \"${body} == null\"\n"
              "                steps:\n" + set_header("CamelHttpResponseCode", "constant", "\"404\"", "                  ")
              + "                  - setBody:\n                      expression:\n                        simple:\n                          expression: '{\"error\": \"unknown sku ${header.sku}\"}'\n")
    if conflict:
        steps += ("              - expression:\n                  simple:\n                    expression: \"${body[qty]} < ${variable.reservation[qty]}\"\n"
                  "                steps:\n" + set_header("CamelHttpResponseCode", "constant", "\"409\"", "                  ")
                  + "                  - setBody:\n                      expression:\n                        simple:\n                          expression: '{\"error\": \"only ${body[qty]} ${header.sku} in stock, ${variable.reservation[qty]} wanted for ${variable.reservation[orderId]}\"}'\n")
    steps += ("            otherwise:\n              steps:\n" + log("Reserved ${variable.reservation[qty]} x ${header.sku} for ${variable.reservation[orderId]}", "                ")
              + "                - setBody:\n                    expression:\n                      simple:\n                        expression: '{\"sku\": \"${header.sku}\", \"reserved\": ${variable.reservation[qty]}, \"remaining\": ${body[qty]}}'\n")
    return route("reserveStock", DIRECT("reserveStock"), steps)
ON_INVALID_400 = ("- onException:\n    exception:\n      - org.apache.camel.support.processor.PredicateValidationException\n    handled:\n      constant:\n        expression: \"true\"\n"
                  "    steps:\n" + set_header("CamelHttpResponseCode", "constant", "\"400\"", "      ")
                  + "      - setBody:\n          expression:\n            simple:\n              expression: '{\"error\": \"orderId and a positive qty are required\"}'\n\n")
os_s1 = REST_OPENAPI + LIST_STOCK
os_s2 = REST_OPENAPI + LIST_STOCK + "\n" + GET_STOCK + "\n" + LOOKUP
os_s3 = REST_OPENAPI + LIST_STOCK + "\n" + GET_STOCK + "\n" + reserve_route(False, False) + "\n" + LOOKUP
os_s4 = REST_OPENAPI_VALIDATED + ON_INVALID_400 + LIST_STOCK + "\n" + GET_STOCK + "\n" + reserve_route(True, False) + "\n" + LOOKUP
os_s5 = REST_OPENAPI_VALIDATED + ON_INVALID_400 + LIST_STOCK + "\n" + GET_STOCK + "\n" + reserve_route(True, True) + "\n" + LOOKUP
JSON_HDR = {"Content-Type": "application/json"}
POST = lambda path, body, status, rx=None: {"method": "POST", "url": "http://localhost:8080" + path, "headers": JSON_HDR, "expect_status": status, **({"body": body} if body is not None else {}), **({"body_regex": rx} if rx else {})}
EXAMPLES.append({
    "name": "contracts-openapi-server", "route_file": OS, "props_file": "application.properties", "wait_seconds": 4,
    "seed": "contracts-openapi-server",
    "initial": {OS: os_s1, "stock-api.json": CONTRACT_V1, "application.properties": PORT_PROPS},
    "steps": [
        {"request": "Add the operation getStock to the contract stock-api.json: GET /stock/{sku} with the path parameter sku, a 200 answering a StockItem and a 404 answering an Error. Then the route getStock (rest-openapi routes each operation to direct:<operationId>): it calls a helper route lookup that sets the body to the stock file (resource:file:stock.json, as listStock does), unmarshals the body with Jackson and picks the SKU with the Groovy expression body.find { it.sku == headers.sku }, which leaves the item as the body, or null; getStock answers the item marshalled to JSON, or a 404 (header CamelHttpResponseCode) with {\"error\": \"unknown sku ${header.sku}\"}.",
         "check": {"file_regex": "getStock", "files": {"stock-api.json": "\"operationId\": \"getStock\""}, "probes": [GET("/api/stock/CAMEL-MUG", 200, "\"sku\":\"CAMEL-MUG\",\"qty\":42"), GET("/api/stock/CAMEL-SOCKS", 404, "unknown sku CAMEL-SOCKS")]},
         "reference": {OS: os_s2, "stock-api.json": CONTRACT_V2}},
        {"request": "Add the operation reserveStock to the contract: POST /stock/{sku}/reserve with a JSON request body Reservation (orderId string, qty integer, both required), a 200 answering a ReservationResult (sku, reserved, remaining), and a 404. Then the route reserveStock: unmarshal the body with Jackson, keep it in a variable reservation, call direct:lookup, answer 404 for an unknown SKU as getStock does, otherwise log \"Reserved ${variable.reservation[qty]} x ${header.sku} for ${variable.reservation[orderId]}\" and answer the JSON {\"sku\": \"${header.sku}\", \"reserved\": ${variable.reservation[qty]}, \"remaining\": ${body[qty]}}.",
         "check": {"file_regex": "reserveStock", "files": {"stock-api.json": "\"operationId\": \"reserveStock\""}, "log_regex": "Reserved 2 x CAMEL-MUG for ORD-1001", "probes": [POST("/api/stock/CAMEL-MUG/reserve", '{"orderId": "ORD-1001", "qty": 2}', 200, "\"reserved\": 2")]},
         "reference": {OS: os_s3, "stock-api.json": CONTRACT_V3}},
        {"request": "Turn on the contract check: clientRequestValidation true in the restConfiguration, so a POST without a body or with the wrong content type gets a 400 from the contract. In reserveStock add a validate step with the simple predicate ${body[orderId]} != null && ${body[qty]} > 0 right after the unmarshal, and a top-level onException for org.apache.camel.support.processor.PredicateValidationException, handled, that answers 400 (CamelHttpResponseCode) with {\"error\": \"orderId and a positive qty are required\"}.",
         "check": {"file_regex": "clientRequestValidation", "file_regex2": "PredicateValidationException", "probes": [POST("/api/stock/CAMEL-MUG/reserve", None, 400), POST("/api/stock/CAMEL-MUG/reserve", '{"orderId": "ORD-1001", "qty": 0}', 400, "positive qty"), POST("/api/stock/CAMEL-MUG/reserve", '{"orderId": "ORD-1001", "qty": 2}', 200, "\"reserved\": 2")], "errors_ok": True},
         "reference": {OS: os_s4}},
        {"request": "Short stock is a conflict: in reserveStock, when the stock's ${body[qty]} is less than ${variable.reservation[qty]} answer 409 with {\"error\": \"only ${body[qty]} ${header.sku} in stock, ${variable.reservation[qty]} wanted for ${variable.reservation[orderId]}\"}.",
         "check": {"file_regex": "409", "probes": [POST("/api/stock/CAMEL-CAP/reserve", '{"orderId": "ORD-1003", "qty": 1}', 409, "only 0 CAMEL-CAP in stock, 1 wanted for ORD-1003"), POST("/api/stock/CAMEL-MUG/reserve", '{"orderId": "ORD-1001", "qty": 2}', 200)], "errors_ok": True},
         "reference": {OS: os_s5}},
    ]})

# ---------------------------------------------------------------- contracts/openapi-client (the openapi-server reference runs next to it as the peer)
OC = "openapi-client.camel.yaml"
OC_PROPS = "stock.api.url=http://localhost:8080\n"
TIMER_ONE = "      uri: timer\n      parameters:\n        timerName: stock\n        repeatCount: 1\n"
def rest_openapi(op, ind="        "):
    return (ind + "- to:\n" + ind + "    uri: rest-openapi\n" + ind + "    parameters:\n" + ind + "      specificationUri: stock-api.json\n"
            + ind + "      operationId: " + op + "\n" + ind + "      host: \"{{stock.api.url}}\"\n" + ind + "      componentName: http\n")
oc_s1 = route("stock-check", TIMER_ONE, set_header("sku", "constant", "CAMEL-MUG") + rest_openapi("getStock") + log("Stock of CAMEL-MUG: ${body}"))
SKU_HDR_LINE = set_header("sku", "simple", "\"${body[sku]}\"", I)
RESERVE_BODY_LINE = I + "- setBody:\n" + I + "    expression:\n" + I + "      simple:\n" + I + "        expression: '{\"orderId\": \"${variable.orderId}\", \"qty\": ${body[qty]}}'\n"
oc_s2 = route("reserve-order-lines", FILE_ORDERS, UNMARSHAL + set_var("orderId", "${body[orderId]}") + split(SKU_HDR_LINE + RESERVE_BODY_LINE + rest_openapi("reserveStock", I) + log("Reservation answer: ${body}", I)))
oc_s3 = route("reserve-order-lines", FILE_ORDERS, UNMARSHAL + set_var("orderId", "${body[orderId]}") + split(set_var("sku", "${body[sku]}", I) + SKU_HDR_LINE + RESERVE_BODY_LINE + rest_openapi("reserveStock", I) + UNMARSHAL_IN + log("${variable.orderId}: reserved ${body[reserved]} x ${body[sku]}, ${body[remaining]} left on the shelf", I)))
ON_409 = ("- onException:\n    exception:\n      - org.apache.camel.http.base.HttpOperationFailedException\n    handled:\n      constant:\n        expression: \"true\"\n"
          "    steps:\n      - log:\n          loggingLevel: WARN\n          message: \"${variable.orderId}: ${variable.sku} not reserved, the stock API answered ${exception.statusCode}: ${exception.responseBody}\"\n\n")
oc_s4 = ON_409 + oc_s3
EXAMPLES.append({
    "name": "contracts-openapi-client", "steps_dir": WEEKLY, "route_file": OC, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "contracts-openapi-client",
    "peer": {"seed": "_peer-openapi-server", "project": "stepwise-ladder/_peer-openapi-server", "name": "stock-api-peer"},
    "initial": {OC: oc_s1, "application.properties": OC_PROPS},
    "steps": [
        {"request": "Replace the timer route by a route reserve-order-lines that reads the orders directory (file, noop true, sortBy file:name), unmarshals each order with Jackson, keeps the order id in a variable orderId, splits the lines and for each line calls the operation reserveStock of the contract (rest-openapi, specificationUri stock-api.json, host {{stock.api.url}}, componentName http) with the header sku from the line (the path parameter) and the body {\"orderId\": \"${variable.orderId}\", \"qty\": ${body[qty]}}; log the answer as \"Reservation answer: ${body}\". The cap is out of stock, so one call fails with a 409 for now.",
         "check": {"file_regex": "reserveStock", "file_regex2": "orders", "log_regex": "Reservation answer: \\{\"sku\": \"CAMEL-TSHIRT\", \"reserved\": 2, \"remaining\": 120\\}", "errors_ok": True},
         "reference": {OC: oc_s2}},
        {"request": "Keep the line's sku in a variable sku as well, unmarshal the JSON answer and log \"${variable.orderId}: reserved ${body[reserved]} x ${body[sku]}, ${body[remaining]} left on the shelf\".",
         "check": {"log_regex": ["ORD-1001: reserved 2 x CAMEL-TSHIRT, 120 left on the shelf", "ORD-1002: reserved 3 x CAMEL-MUG, 42 left on the shelf"], "errors_ok": True},
         "reference": {OC: oc_s3}},
        {"request": "Handle the conflict: add a top-level onException for org.apache.camel.http.base.HttpOperationFailedException, handled true, that logs at WARN \"${variable.orderId}: ${variable.sku} not reserved, the stock API answered ${exception.statusCode}: ${exception.responseBody}\", so the cap's 409 is a warning and the rest of the order goes on.",
         "check": {"file_regex": "HttpOperationFailedException", "log_regex": ["ORD-1003: CAMEL-CAP not reserved, the stock API answered 409", "ORD-1003: reserved 2 x CAMEL-MUG, 42 left on the shelf"], "errors_ok": True},
         "reference": {OC: oc_s4}},
    ]})


# ================================================================ the new set (2026-10-18), written to steps-new/
# Claus, Oct 18: messaging, the EIPs the ladder never uses, code-first REST and AI. Kept out of steps-ladder/ so the
# nightly 71 steps stay comparable; run with BENCH_STEPS_DIR=steps-new run-stepwise-ladder.sh <tag> [k].
NEW = "steps-new"

# ---------------------------------------------------------------- connect-service/kafka-orders (Kafka started with camel infra)
KO = "kafka-orders.camel.yaml"
# no pollTimeoutMs: since CAMEL-25753 (Oct 18) a camel-kafka consumer stops without waiting for its current poll, so a
# reload with several Kafka routes ends within the 5 s shutdown timeout of camel run --dev
KO_PROPS = "camel.component.kafka.brokers=localhost:9092\n"
def kafka_from(topic):
    # earliest: every reload starts the consumers in a new random group, which then reads the topic from the start
    return "      uri: kafka\n      parameters:\n        topic: " + topic + "\n        autoOffsetReset: earliest\n"
def kafka_to(topic, ind="        "):
    return ind + "- to:\n" + ind + "    uri: kafka\n" + ind + "    parameters:\n" + ind + "      topic: " + topic + "\n"
KO_VALIDATE = route("validate-order", DIRECT("validate-order"),
                    "        - choice:\n            when:\n              - expression:\n                  simple:\n"
                    "                    expression: \"${header.status} != 'paid'\"\n                steps:\n"
                    + log("Order ${header.orderId} is ${header.status}, not published", "                  ")
                    + "                  - stop: {}\n            otherwise:\n              steps:\n"
                    + log("Order ${header.orderId} validated", "                "))
def ko_incoming(validate, key):
    return route("incoming-orders", FILE_ORDERS,
                 set_header("orderId", "jsonpath", "\"$.orderId\"") + set_header("status", "jsonpath", "\"$.status\"")
                 + ("        - to:\n            uri: direct:validate-order\n" if validate else "")
                 + (set_header("CamelKafkaKey", "simple", "\"${header.orderId}\"") if key else "")
                 + kafka_to("orders") + log("Published ${header.orderId} to the orders topic"))
def ko_dispatch(fan_out, key):
    return route("dispatch", kafka_from("orders"),
                 (log("Dispatching ${header.CamelKafkaKey} from partition ${header.CamelKafkaPartition} offset ${header.CamelKafkaOffset}")
                  if key else log("Received ${header.orderId} from the orders topic"))
                 + ("        - multicast:\n            steps:\n" + kafka_to("fulfilment", "              ")
                    + kafka_to("notifications", "              ") if fan_out else ""))
KO_DEPARTMENTS = ("\n" + route("fulfilment", kafka_from("fulfilment"),
                               UNMARSHAL + log("Fulfilment: ${body[lines].size()} line(s) of ${body[orderId]} to the warehouse"))
                  + "\n" + route("notification", kafka_from("notifications"),
                                 UNMARSHAL + log("Notification: email to customer ${body[customer]} about ${body[orderId]}")))
ko_s1 = ko_incoming(False, False) + "\n" + ko_dispatch(False, False)
ko_s2 = ko_incoming(True, False) + "\n" + KO_VALIDATE + "\n" + ko_dispatch(False, False)
ko_s3 = ko_incoming(True, False) + "\n" + KO_VALIDATE + "\n" + ko_dispatch(True, False) + KO_DEPARTMENTS
ko_s4 = ko_incoming(True, True) + "\n" + KO_VALIDATE + "\n" + ko_dispatch(True, True) + KO_DEPARTMENTS
# step 4 (Claus, Dec 10): the Citrus test of the Kafka flow. The test sends its own order to the orders topic with a
# record key, so it does not depend on what the app published before (the topic keeps the orders of every reload); the
# endpoint may be a named endpoint of the test (endpoints: - kafka:) or a kafka: endpoint URI. No sample test in the
# project: since SourceValidator.isCitrusTest the write tools take a new test file. The reference passed with camel
# test run in 27 s (Dec 10); with a wrong log line it fails after the 2 minutes of the verify.
KO_TEST = "test/kafka-orders.citrus.it.yaml"
KO_T4 = ("name: kafka-orders-test\ndescription: An order sent to the orders topic is dispatched to fulfilment\n"
         "endpoints:\n  - kafka:\n      name: ordersTopic\n      topic: orders\n      server: localhost:9092\nactions:\n"
         "  - camel:\n      cli:\n        run:\n          integration:\n            name: \"kafka-orders\"\n"
         "            file: \"../kafka-orders.camel.yaml\"\n            systemProperties:\n              file: \"../application.properties\"\n"
         "  - camel:\n      cli:\n        verify:\n          integration: \"kafka-orders\"\n"
         "          logMessage: \"Published ORD-1001 to the orders topic\"\n"
         "  - send:\n      endpoint: ordersTopic\n      message:\n        headers:\n          - name: citrus_kafka_messageKey\n"
         "            value: \"ORD-2001\"\n        body:\n"
         "          data: '{\"orderId\": \"ORD-2001\", \"customer\": \"C-900\", \"country\": \"DK\", \"status\": \"paid\", \"lines\": [{\"sku\": \"CAMEL-MUG\", \"qty\": 4, \"price\": 9.50}]}'\n"
         "  - camel:\n      cli:\n        verify:\n          integration: \"kafka-orders\"\n"
         "          logMessage: \"Dispatching ORD-2001 from partition\"\n"
         "  - camel:\n      cli:\n        verify:\n          integration: \"kafka-orders\"\n"
         "          logMessage: \"Fulfilment: 1 line(s) of ORD-2001 to the warehouse\"\n")
# step 5 (Claus, Dec 10): test first. The notification route publishes an email event with the total of the order to the
# topic emails, and a Citrus test receives the event of its own order from that topic. The topic keeps the events of the
# orders of every run (ORD-1001 has the total 49.4), so the test selects its record by key: receive select:
# "citrus_kafka_messageKey = 'ORD-2002' AND event-lookback-window = 'PT1M'" (Citrus refuses a key selector without a
# window); the key comes with the kafka.KEY header the consumers of notifications and orders pass on. Without the select
# the test reads the event of ORD-1001; with the step 4 route it finds no record. Two runs of the test within the
# window find two records ("More than one matching record"): the rounds of a night are far more apart. A select
# looks only at the records the topic has when the receive starts, it does not wait for one: the reference waits for
# the log of the notification of ORD-2002 first (qwen4's test without that wait received at the start of the app
# and found nothing, cctest2). The harness
# starts Kafka fresh for every pass: on a Kafka with the topics of many earlier runs, the app replays them all at its
# start (autoOffsetReset earliest in a new group) and the event of the test came after the receive gave up (Dec 10).
# The reference passed with camel test run in 27 s, and in the harness in 39 s (koref5b, Dec 10).
KO_EMAIL = (set_body("groovy", "\"[orderId: body.orderId, customer: body.customer, total: body.lines.sum { it.qty * it.price }]\"")
            + MARSHAL_JSON + kafka_to("emails"))
KO_NOTIFY_LOG = log("Notification: email to customer ${body[customer]} about ${body[orderId]}")
ko_s5 = ko_s4.replace(KO_NOTIFY_LOG, KO_NOTIFY_LOG + KO_EMAIL)
assert ko_s5 != ko_s4
KO5_TEST = "test/kafka-emails.citrus.it.yaml"
KO_T5 = 'name: kafka-emails-test\ndescription: The notification of an order publishes its email event with the total\nendpoints:\n  - kafka:\n      name: ordersTopic\n      topic: orders\n      server: localhost:9092\n  - kafka:\n      name: emailsTopic\n      topic: emails\n      server: localhost:9092\nactions:\n  - camel:\n      cli:\n        run:\n          integration:\n            name: "kafka-orders"\n            file: "../kafka-orders.camel.yaml"\n            systemProperties:\n              file: "../application.properties"\n  - camel:\n      cli:\n        verify:\n          integration: "kafka-orders"\n          logMessage: "Published ORD-1001 to the orders topic"\n  - send:\n      endpoint: ordersTopic\n      message:\n        headers:\n          - name: citrus_kafka_messageKey\n            value: "ORD-2002"\n        body:\n          data: \'{"orderId": "ORD-2002", "customer": "C-901", "country": "SE", "status": "paid", "lines": [{"sku": "CAMEL-MUG", "qty": 3, "price": 9.50}, {"sku": "CAMEL-CAP", "qty": 1, "price": 14.00}]}\'\n  - camel:\n      cli:\n        verify:\n          integration: "kafka-orders"\n          logMessage: "Notification: email to customer C-901 about ORD-2002"\n  - receive:\n      endpoint: emailsTopic\n      select: "citrus_kafka_messageKey = \'ORD-2002\' AND event-lookback-window = \'PT1M\'"\n      message:\n        body:\n          data: \'{"orderId": "ORD-2002", "customer": "C-901", "total": 42.5}\'\n'
EXAMPLES.append({
    "name": "connect-service-kafka-orders", "route_file": KO, "props_file": "application.properties", "wait_seconds": 20,
    "seed": "connect-service-kafka-orders", "infra": ["kafka"], "steps_dir": NEW,
    "initial": {KO: ko_s1, "application.properties": KO_PROPS},
    "steps": [
        {"request": "Only paid orders may be published to Kafka. Add a route validate-order from direct:validate-order with a choice: when the status header is not paid, log \"Order ${header.orderId} is ${header.status}, not published\" and stop the message; otherwise log \"Order ${header.orderId} validated\". Call it from incoming-orders before the order is sent to the orders topic.",
         "check": {"file_regex": "validate-order", "log_regex": ["Order ORD-1003 is pending, not published", "Order ORD-1001 validated", "Published ORD-1001 to the orders topic"], "log_not_regex": "Published ORD-1003"},
         "reference": {KO: ko_s2}},
        {"request": "Fan out the orders in dispatch: send each one with a multicast to two more topics, fulfilment and notifications. Add a route fulfilment that consumes the fulfilment topic from the earliest offset, unmarshals the JSON with Jackson and logs \"Fulfilment: ${body[lines].size()} line(s) of ${body[orderId]} to the warehouse\", and a route notification that consumes the notifications topic the same way and logs \"Notification: email to customer ${body[customer]} about ${body[orderId]}\".",
         "check": {"file_regex": "multicast", "log_regex": ["Fulfilment: 2 line\\(s\\) of ORD-1001 to the warehouse", "Notification: email to customer C-482 about ORD-1001"]},
         "reference": {KO: ko_s3}},
        {"request": "Publish each order with its order id as the Kafka record key, and change the log of dispatch to \"Dispatching ${header.CamelKafkaKey} from partition ${header.CamelKafkaPartition} offset ${header.CamelKafkaOffset}\".",
         "check": {"log_regex": "Dispatching ORD-1001 from partition \\d+ offset \\d+"},
         "reference": {KO: ko_s4}},
        {"request": "Write a Citrus test for the Kafka flow in test/kafka-orders.citrus.it.yaml, in the Citrus YAML DSL. The test runs the integration kafka-orders.camel.yaml with application.properties, sends the paid order {\"orderId\": \"ORD-2001\", \"customer\": \"C-900\", \"country\": \"DK\", \"status\": \"paid\", \"lines\": [{\"sku\": \"CAMEL-MUG\", \"qty\": 4, \"price\": 9.50}]} to the orders topic of the Kafka broker at localhost:9092 with ORD-2001 as the record key, and verifies that the integration logs \"Dispatching ORD-2001 from partition\" and \"Fulfilment: 1 line(s) of ORD-2001 to the warehouse\". After your change the test is run with camel test run test/kafka-orders.citrus.it.yaml.",
         # the dispatch log of step 3 stays: the test passes only when the record key reaches it. The order may be in
         # the test or in a file under test/ that the test reads
         "check": {"test_run": KO_TEST, "file_regex": "Dispatching \\$\\{header\\.CamelKafkaKey\\}",
                   "files": {KO_TEST: "Fulfilment: 1 line\\(s\\) of (ORD-2001|\\$\\{\\w+\\}) to the warehouse"},
                   "test_data": {KO_TEST: "ORD-2001"}},
         "reference": {KO_TEST: KO_T4}},
        {"request": "Work test first. The notification route must also publish an email event to the topic emails: the JSON {\"orderId\": ..., \"customer\": ..., \"total\": ...}, where total is the sum of qty times price over the lines of the order. First write a Citrus test in test/kafka-emails.citrus.it.yaml, in the Citrus YAML DSL: it runs the integration kafka-orders.camel.yaml with application.properties, sends the paid order {\"orderId\": \"ORD-2002\", \"customer\": \"C-901\", \"country\": \"SE\", \"status\": \"paid\", \"lines\": [{\"sku\": \"CAMEL-MUG\", \"qty\": 3, \"price\": 9.50}, {\"sku\": \"CAMEL-CAP\", \"qty\": 1, \"price\": 14.00}]} to the orders topic with ORD-2002 as the record key, and receives from the emails topic the event of ORD-2002 (the topic also has the events of other orders) with customer C-901 and total 42.5. Then change the route so that the test passes. After your change the test is run with camel test run test/kafka-emails.citrus.it.yaml.",
         # the route publishes to emails; the test expects the total of its order (42.5, or 42.50 as written)
         "check": {"test_run": KO5_TEST, "file_regex": "topic: emails|kafka:emails",
                   "files": {KO5_TEST: "42\\.50?"}, "test_data": {KO5_TEST: "ORD-2002"}},
         "reference": {KO: ko_s5, KO5_TEST: KO_T5}},
    ]})


# ---------------------------------------------------------------- connect-service/jms-request-reply (Artemis started with camel infra)
# Claus, Oct 18: "we need traditional messaging also". The start has no broker connection: connecting to Artemis is
# the first request (in September the model reached for amqp with inline credentials there).
JR = "jms-request-reply.camel.yaml"
JR_CF = ("# The broker started by: camel infra run artemis\n"
         "camel.beans.artemisCF = #class:org.apache.activemq.artemis.jms.client.ActiveMQConnectionFactory\n"
         "camel.beans.artemisCF.brokerURL = tcp://localhost:61616\ncamel.beans.artemisCF.user = artemis\n"
         "camel.beans.artemisCF.password = artemis\ncamel.component.jms.connection-factory = #bean:artemisCF\n")
def jms_from(kind, name):
    return "      uri: jms\n      parameters:\n        destinationType: " + kind + "\n        destinationName: " + name + "\n"
def jms_to(kind, name, ind="        ", more=""):
    return (ind + "- to:\n" + ind + "    uri: jms\n" + ind + "    parameters:\n" + ind + "      destinationType: " + kind + "\n"
            + ind + "      destinationName: " + name + "\n" + more)
JR_HEADERS = set_header("orderId", "jsonpath", "\"$.orderId\"") + set_header("customer", "jsonpath", "\"$.customer\"")
def jr_intake(queue):
    return route("order-intake", FILE_ORDERS, JR_HEADERS + (jms_to("queue", "orders") + log("Order ${header.orderId} put on the queue")
                                                           if queue else log("Order ${header.orderId} received")))
JR_ASK = (jms_to("queue", "stock", more="              exchangePattern: InOut\n            variableReceive: answer\n")
          + log("Stock service answered for ${header.orderId}: ${variable.answer}"))
JR_FAIL = ("        - filter:\n            expression:\n              simple:\n                expression: \"${variable.answer} != 'reserved'\"\n"
           "            steps:\n              - throwException:\n                  exceptionType: java.lang.IllegalStateException\n"
           "                  message: \"${variable.answer} for ${header.orderId}\"\n")
JR_DLC = ("    errorHandler:\n      deadLetterChannel:\n        deadLetterUri: \"jms:queue:orders.dead\"\n        useOriginalMessage: true\n"
          "        redeliveryPolicy:\n          maximumRedeliveries: 3\n          redeliveryDelay: 1000\n")
def jr_reserve(ask, dlc, topic):
    steps = (log("Reserving ${header.orderId} for customer ${header.customer}") + (JR_ASK if ask else "")
             + (JR_FAIL if dlc else "") + (jms_to("topic", "orders.reserved") if topic else ""))
    return "- route:\n    id: reserve-order\n" + (JR_DLC if dlc else "") + "    from:\n" + jms_from("queue", "orders") + "      steps:\n" + steps
JR_STOCK = route("stock-service", jms_from("queue", "stock"),
                 UNMARSHAL + "        - setVariable:\n            name: order\n            expression:\n              simple:\n                expression: \"${body}\"\n"
                 + "        - setBody:\n            expression:\n              constant:\n                expression: \"resource:file:stock.json\"\n"
                 + UNMARSHAL + "        - setBody:\n            expression:\n              groovy:\n                expression: \"def missing = variables.order.lines.find "
                 "{ line -> (body.find { it.sku == line.sku }?.qty ?: 0) < line.qty }; missing ? 'not enough ' + missing.sku : 'reserved'\"\n")
# the stock service of step 2 answers reserved for every order: step 2 is the request-reply, step 3 the stock logic
JR_STOCK_STUB = route("stock-service", jms_from("queue", "stock"), const("reserved"))
JR_DEAD = route("dead-orders", jms_from("queue", "orders.dead"), log("Dead order ${header.orderId}"))
JR_TOPIC = (route("shipping", jms_from("topic", "orders.reserved"), log("Shipping ${header.orderId}")) + "\n"
            + route("invoicing", jms_from("topic", "orders.reserved"), log("Invoicing ${header.orderId}")))
jr_s1 = jr_intake(False)
jr_s2 = jr_intake(True) + "\n" + jr_reserve(False, False, False)
jr_s3_stub = jr_intake(True) + "\n" + jr_reserve(True, False, False) + "\n" + JR_STOCK_STUB
jr_s3 = jr_intake(True) + "\n" + jr_reserve(True, False, False) + "\n" + JR_STOCK
jr_s4 = jr_intake(True) + "\n" + jr_reserve(True, True, False) + "\n" + JR_STOCK + "\n" + JR_DEAD
jr_s5 = jr_intake(True) + "\n" + jr_reserve(True, True, True) + "\n" + JR_STOCK + "\n" + JR_DEAD + "\n" + JR_TOPIC
# step 6 (Claus, Dec 10): the Citrus test of the stock service. The test asks the stock queue itself with request-reply
# (a jms synchronous endpoint), so it checks the answers of stock-service, which the log checks of steps 2-3 only
# see through reserve-order. It does not receive from orders.dead or orders.reserved: the routes of the app
# consume those too. Citrus has no JMS client of its own: the connection factory class comes with a
# "# deps:" modeline. The reference passed with camel test run in 12 s (Dec 10); a wrong answer fails it at once.
JR_TEST = "test/jms-request-reply.citrus.it.yaml"
JR_T6 = '# deps: org.apache.activemq:artemis-jakarta-client:2.57.0\nname: jms-request-reply-test\ndescription: The stock service answers whether an order can be reserved\nconfiguration:\n  beans:\n    - name: artemisCF\n      type: org.apache.activemq.artemis.jms.client.ActiveMQConnectionFactory\n      properties:\n        brokerURL: tcp://localhost:61616\n        user: artemis\n        password: artemis\nendpoints:\n  - jms:\n      synchronous:\n        name: stockService\n        destination: stock\n        connectionFactory: artemisCF\nactions:\n  - camel:\n      cli:\n        run:\n          integration:\n            name: "jms-request-reply"\n            file: "../jms-request-reply.camel.yaml"\n            systemProperties:\n              file: "../application.properties"\n  - camel:\n      cli:\n        verify:\n          integration: "jms-request-reply"\n          logMessage: "Stock service answered for ORD-1001: reserved"\n  - send:\n      endpoint: stockService\n      message:\n        body:\n          data: \'{"orderId": "ORD-3001", "customer": "C-900", "country": "DK", "status": "paid", "lines": [{"sku": "CAMEL-MUG", "qty": 2, "price": 9.50}]}\'\n  - receive:\n      endpoint: stockService\n      message:\n        body:\n          data: "reserved"\n  - send:\n      endpoint: stockService\n      message:\n        body:\n          data: \'{"orderId": "ORD-3002", "customer": "C-900", "country": "DK", "status": "paid", "lines": [{"sku": "CAMEL-MUG", "qty": 1, "price": 9.50}, {"sku": "CAMEL-CAP", "qty": 1, "price": 14.00}]}\'\n  - receive:\n      endpoint: stockService\n      message:\n        body:\n          data: "not enough CAMEL-CAP"\n'
EXAMPLES.append({
    "name": "connect-service-jms-request-reply", "route_file": JR, "props_file": "application.properties", "wait_seconds": 15,
    "seed": "connect-service-jms-request-reply", "infra": ["artemis"], "steps_dir": NEW,
    "initial": {JR: jr_s1, "application.properties": "# application properties\n"},
    "steps": [
        {"request": "Connect to the ActiveMQ Artemis broker that camel infra started (tcp://localhost:61616, user artemis, password artemis) and send each order to the queue orders with the jms component, logging \"Order ${header.orderId} put on the queue\" instead of received. Add a route reserve-order that takes the orders off the queue and logs \"Reserving ${header.orderId} for customer ${header.customer}\". The integration is restarted after your change, so new connection settings apply.",
         # a reload does not apply new camel.beans.* and camel.component.* properties: the jms component it creates has
         # no connection factory ("connectionFactory must be specified", jref1, Oct 18), so this step restarts
         "check": {"log_regex": ["Order ORD-1001 put on the queue", "Reserving ORD-1001 for customer C-482"]},
         "reference": {JR: jr_s2, "application.properties": JR_CF}, "restart": True},
        # Claus, Nov 2: the request-reply and the stock logic were one step, which passed 1 of 36 runs (r21 to r25; every
        # r25 run used all 25 calls), so they are two steps now, and the stock step names Groovy, as a person would
        {"request": "Add a route stock-service on the queue stock that answers \"reserved\" for every order. In reserve-order, ask the stock service with request-reply, keep the order as the body, and log \"Stock service answered for ${header.orderId}: <the answer>\".",
         # the order stays the body, where a reply that replaced the body passed before (r21n-1). Any way of keeping
         # it counts (Claus, Oct 28: variableReceive is not common): the answer in a variable (variableReceive), an
         # enrich with an aggregationStrategy, or the order kept before the call and set back as the body after it
         # ORD-1003 may get the real answer too: this step checks the request-reply, not the stock logic
         "check": {"log_regex": ["Stock service answered for ORD-1001: reserved",
                                 "Stock service answered for ORD-1003: (?:reserved|not enough CAMEL-CAP)"],
                   "file_regex": "id: reserve-order(?:(?!- route:)[\\s\\S])*(?:variableReceive|aggregationStrategy"
                                 # a variable or property set from ${body} before the call to stock, and set back as the
                                 # body after it (the same name, so the answer kept in a variable does not count)
                                 "|set(?:Variable|Property):\\s*\\n\\s*name: \"?(\\w+)\"?\\s*\\n(?:(?!\\n\\s*- )[\\s\\S])*\\$\\{body\\}"
                                 "(?:(?!- route:)[\\s\\S])*stock(?:(?!- route:)[\\s\\S])*setBody:(?:(?!\\n\\s*- )[\\s\\S])*"
                                 "\\$\\{(?:variable|exchangeProperty)\\.\\1\\})"},
         "reference": {JR: jr_s3_stub}},
        {"request": "Make stock-service answer whether the order (the JSON body) can be reserved: \"reserved\" when stock.json has enough of every line, otherwise \"not enough <sku>\" for the first line that is short. Use a Groovy expression to compare the lines of the order with stock.json.",
         "check": {"log_regex": ["Stock service answered for ORD-1001: reserved", "Stock service answered for ORD-1003: not enough CAMEL-CAP"]},
         "reference": {JR: jr_s3}},
        {"request": "An order the stock service cannot reserve must fail: redeliver it 3 times, one second apart, and then move the original order to the queue orders.dead, where a route dead-orders logs \"Dead order ${header.orderId}\".",
         "check": {"file_regex": "maximumRedeliveries", "log_regex": "Dead order ORD-1003", "errors_ok": True},
         "reference": {JR: jr_s4}},
        {"request": "Publish each reserved order to the topic orders.reserved, and add two routes, shipping and invoicing, that subscribe to it and log \"Shipping ${header.orderId}\" and \"Invoicing ${header.orderId}\".",
         "check": {"log_regex": ["Shipping ORD-1001", "Invoicing ORD-1001"], "log_not_regex": "Shipping ORD-1003", "errors_ok": True},
         "reference": {JR: jr_s5}},
        {"request": "Write a Citrus test for the stock service in test/jms-request-reply.citrus.it.yaml, in the Citrus YAML DSL. The test runs the integration jms-request-reply.camel.yaml with application.properties and asks the stock service with request-reply on the queue stock of the Artemis broker (tcp://localhost:61616, user artemis, password artemis): the order {\"orderId\": \"ORD-3001\", \"customer\": \"C-900\", \"country\": \"DK\", \"status\": \"paid\", \"lines\": [{\"sku\": \"CAMEL-MUG\", \"qty\": 2, \"price\": 9.50}]} must get the answer \"reserved\", and the order {\"orderId\": \"ORD-3002\", \"customer\": \"C-900\", \"country\": \"DK\", \"status\": \"paid\", \"lines\": [{\"sku\": \"CAMEL-MUG\", \"qty\": 1, \"price\": 9.50}, {\"sku\": \"CAMEL-CAP\", \"qty\": 1, \"price\": 14.00}]} must get \"not enough CAMEL-CAP\". After your change the test is run with camel test run test/jms-request-reply.citrus.it.yaml.",
         # the answers must be in the test (a receive or an assert), and the orders it sends may be in files under test/
         "check": {"test_run": JR_TEST, "files": {JR_TEST: "not enough CAMEL-CAP"},
                   "test_data": {JR_TEST: "ORD-3002"}},
         "reference": {JR_TEST: JR_T6}},
    ]})


# ---------------------------------------------------------------- route/enrich-and-dedupe (idempotent consumer, pollEnrich, wire tap)
# The ladder never used these EIPs. The shop sent ORD-1001 twice (resent-order-1001.json); the repository is in memory
# and a reload recreates it, so every step sees the orders again (a repository that outlives reloads would hide them).
ED = "enrich-and-dedupe.camel.yaml"
ED_BEANS = "- beans:\n    - name: orderIds\n      type: org.apache.camel.support.processor.idempotent.MemoryIdempotentRepository\n\n"
ED_RECEIVED = UNMARSHAL + log("Order ${body[orderId]} received")
def ed_accepted(enrich, tap):
    ind = " " * 22
    body = log("Order ${body[orderId]} accepted", ind)
    if enrich:
        # the example puts the file name in a variable: pollEnrich's file consumer evaluates fileName with the variables
        # and headers of the message, not its body (${body[customer]} there fails, the CAMEL-21733 poll optimization)
        body += (set_var("customerFile", "${body[customer]}.json", ind)
                 + ind + "- pollEnrich:\n" + ind + "    expression:\n" + ind + "      simple:\n"
                 + ind + "        expression: \"file:customers?fileName=${variable.customerFile}&noop=true&idempotent=false\"\n"
                 + ind + "    timeout: 2000\n" + ind + "    variableReceive: customer\n"
                 + ind + "- unmarshal:\n" + ind + "    variableSend: customer\n" + ind + "    variableReceive: customer\n"
                 + ind + "    json:\n" + ind + "      library: Jackson\n"
                 + log("Order ${body[orderId]} for ${variable.customer[name]} (${variable.customer[tier]})", ind))
    if tap:
        body += ind + "- wireTap:\n" + ind + "    uri: direct:audit\n"
    return body
def ed_idem(accepted):
    return ("        - idempotentConsumer:\n            expression:\n              simple:\n                expression: \"${body[orderId]}\"\n"
            "            idempotentRepository: orderIds\n            skipDuplicate: false\n            steps:\n"
            "              - choice:\n                  when:\n                    - expression:\n                        simple:\n"
            "                          expression: \"${exchangeProperty.CamelDuplicateMessage} == true\"\n                      steps:\n"
            + log("Order ${body[orderId]} is a duplicate, skipped", " " * 24)
            + "                  otherwise:\n                    steps:\n" + accepted)
ED_AUDIT = route("audit", DIRECT("audit"),
                 set_header("CamelFileName", "simple", "\"${body[orderId]}.json\"")
                 + "        - marshal:\n            json:\n              library: Jackson\n"
                 + "        - to:\n            uri: file\n            parameters:\n              directoryName: audit\n"
                 + log("Audited ${header.CamelFileName}"))
ed_s1 = route("incoming-orders", FILE_ORDERS, ED_RECEIVED)
ed_s2 = ED_BEANS + route("incoming-orders", FILE_ORDERS, ED_RECEIVED + ed_idem(ed_accepted(False, False)))
ed_s3 = ED_BEANS + route("incoming-orders", FILE_ORDERS, ED_RECEIVED + ed_idem(ed_accepted(True, False)))
ed_s4 = ED_BEANS + route("incoming-orders", FILE_ORDERS, ED_RECEIVED + ed_idem(ed_accepted(True, True))) + "\n" + ED_AUDIT
EXAMPLES.append({
    "name": "route-enrich-and-dedupe", "route_file": ED, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "route-enrich-and-dedupe", "steps_dir": NEW,
    "initial": {ED: ed_s1, "application.properties": DATA_DIR + "audit\n"},
    "steps": [
        {"request": "The shop sometimes sends an order twice: resent-order-1001.json is ORD-1001 again. Accept each order id only once with an idempotent consumer and an in-memory repository: log \"Order ${body[orderId]} accepted\" for a new order id, and \"Order ${body[orderId]} is a duplicate, skipped\" for one seen before.",
         "check": {"file_regex": "idempotentConsumer", "log_regex": ["Order ORD-1001 accepted", "Order ORD-1003 accepted", "Order ORD-1001 is a duplicate, skipped"]},
         "reference": {ED: ed_s2}},
        {"request": "Enrich each accepted order with its customer: read customers/<customer>.json with pollEnrich, keep the order as the body, and log \"Order ${body[orderId]} for <name> (<tier>)\" with the customer's name and tier.",
         # the order stays the body, as the request says: the log reads its id with ${body[orderId]} (r20: the 8 runs
         # whose log was right had replaced the body with the customer)
         "check": {"file_regex": "pollEnrich", "file_regex2": "Order \\$\\{body\\[orderId\\]\\} for",
                   "log_regex": ["Order ORD-1001 for Anna Jensen \\(gold\\)", "Order ORD-1003 for Emily Carter \\(bronze\\)"]},
         "reference": {ED: ed_s3}},
        {"request": "Copy each accepted order as JSON to audit/<orderId>.json with a wire tap, so the copy does not hold the order up, and log \"Audited <orderId>.json\" when a copy is written.",
         "check": {"file_regex": "wireTap", "log_regex": "Audited ORD-1001.json", "files": {"audit/ORD-1001.json": "ORD-1001"}},
         "reference": {ED: ed_s4}},
    ]})


# ---------------------------------------------------------------- route/dynamic-routing (recipient list, failover load balancer, throttle)
DR = "dynamic-routing.camel.yaml"
DR_INCOMING = (UNMARSHAL + log("Order ${body[orderId]} for ${body[country]}, ${body[status]}"))
DR_RECIPIENTS = ("        - recipientList:\n            expression:\n              simple:\n"
                 "                expression: \"direct:warehouse-${body[country]},direct:billing-${body[status]}\"\n")
def dr_warehouse(country, throttle=False):
    steps = ("        - throttle:\n            expression:\n              constant:\n                expression: \"1\"\n"
             "            timePeriodMillis: 1000\n" if throttle else "") + log("Warehouse " + country + " picks ${body[orderId]}")
    return route("warehouse-" + country, DIRECT("warehouse-" + country), steps)
DR_FAILOVER = ("        - loadBalance:\n            failoverLoadBalancer:\n              inheritErrorHandler: false\n"
               "              exception:\n                - java.lang.IllegalStateException\n            steps:\n"
               "              - to:\n                  uri: direct:invoice-primary\n              - to:\n                  uri: direct:invoice-backup\n")
DR_PENDING = route("billing-pending", DIRECT("billing-pending"), log("No invoice for ${body[orderId]} until it is paid"))
DR_PRIMARY = ("- route:\n    id: invoice-primary\n    errorHandler:\n      noErrorHandler: {}\n    from:\n" + DIRECT("invoice-primary")
              + "      steps:\n        - throwException:\n            exceptionType: java.lang.IllegalStateException\n"
              "            message: \"The invoice service is down\"\n")
DR_BACKUP = route("invoice-backup", DIRECT("invoice-backup"), log("Invoice for ${body[orderId]} via the backup service"))
def dr_state(failover, throttle):
    parts = [route("incoming-orders", FILE_ORDERS, DR_INCOMING + DR_RECIPIENTS), dr_warehouse("DK"), dr_warehouse("DE"),
             dr_warehouse("US", throttle),
             route("billing-paid", DIRECT("billing-paid"), DR_FAILOVER if failover else log("Invoice for ${body[orderId]}")),
             DR_PENDING]
    if failover:
        parts += [DR_PRIMARY, DR_BACKUP]
    return "\n".join(parts)
EXAMPLES.append({
    "name": "route-dynamic-routing", "route_file": DR, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "route-dynamic-routing", "steps_dir": NEW,
    "initial": {DR: route("incoming-orders", FILE_ORDERS, DR_INCOMING), "application.properties": "# application properties\n"},
    "steps": [
        {"request": "Send each order with a recipient list to two endpoints computed from the order: direct:warehouse-<country> and direct:billing-<status>. Add a route for each: warehouse-DK, warehouse-DE and warehouse-US log \"Warehouse <country> picks ${body[orderId]}\", billing-paid logs \"Invoice for ${body[orderId]}\", and billing-pending logs \"No invoice for ${body[orderId]} until it is paid\".",
         "check": {"file_regex": "recipientList", "log_regex": ["Warehouse DK picks ORD-1001", "Warehouse US picks ORD-1003", "Invoice for ORD-1001", "No invoice for ORD-1003 until it is paid"]},
         "reference": {DR: dr_state(False, False)}},
        {"request": "The invoice service has a primary and a backup. Bill a paid order through a failover load balancer: first a route invoice-primary, which is down (it throws an IllegalStateException), then a route invoice-backup that logs \"Invoice for ${body[orderId]} via the backup service\".",
         # the primary fails on every paid order: a correct failover that leaves the error handler's log is fine too
         "check": {"file_regex": "failover", "log_regex": ["Invoice for ORD-1001 via the backup service", "Invoice for ORD-1002 via the backup service"], "errors_ok": True},
         "reference": {DR: dr_state(True, False)}},
        {"request": "The US warehouse takes at most one order per second: throttle the route warehouse-US.",
         "check": {"file_regex": "throttle", "log_regex": "Warehouse US picks ORD-1003", "errors_ok": True},
         "reference": {DR: dr_state(True, True)}},
    ]})


# ---------------------------------------------------------------- route/batch-file (streaming split, CSV per line, rejects)
# Wave 2 (Nov 11 2026): no example used a streaming split. Two settlement files of 5000 payments; 2026-11-10 has two
# amounts that are not a number (N/A, 1O.50). The provider route copies samples/ into inbox/ (noop: true), so every
# reload processes both files again: the rejects file then holds the two lines more than once, hence a search, not the
# whole file. The amounts must be compared as numbers: as text "1633.36" >= "500" is false and "60.00" >= "500" true.
# A correct step 1 throws on the bad lines (the amount does not convert), so step 1 allows errors. From step 2 the doTry
# handles them, and a handled failure is not an error (Claus, Nov 11 2026).
BF = "batch-file.camel.yaml"
BF_PROVIDER = """- route:
    id: provider
    from:
      uri: file
      parameters:
        directoryName: samples
        noop: true
        sortBy: "file:name"
      steps:
        - to:
            uri: file
            parameters:
              directoryName: inbox

"""
BF_FROM = """- route:
    id: settlement
    from:
      uri: file
      parameters:
        directoryName: inbox
        include: ".*\\\\.csv"
        move: done
        moveFailed: failed
        sortBy: "file:name"
      steps:
        - log:
            message: "Settlement ${file:name} received: ${file:size} bytes"
"""
BF_SPLIT = """        - split:
            expression:
              tokenize:
                token: "\\n"
                skipFirst: true
            streaming: true
            steps:
"""
BF_READ = """                    - unmarshal:
                        csv:
                          header: "paymentId,orderId,customer,amount,currency"
                          useMaps: true
                    - setBody:
                        expression:
                          simple:
                            expression: "${body[0]}"
                    - setVariable:
                        name: amount
                        expression:
                          simple:
                            expression: "${body[amount]}"
                            resultType: java.math.BigDecimal
                    - filter:
                        expression:
                          simple:
                            expression: "${variable.amount} >= 500"
                        steps:
                          - log:
                              message: "Large payment ${body[paymentId]} for ${body[orderId]}: ${variable.amount} EUR"
"""
BF_LINE = """              - setVariable:
                  name: line
                  expression:
                    simple:
                      expression: "${body}"
"""
BF_TRY = """              - doTry:
                  steps:
""" + BF_READ + """                  doCatch:
                    - exception:
                        - java.lang.Exception
                      steps:
                        - log:
                            message: "Rejected from ${file:name}: ${variable.line}"
                        - setBody:
                            expression:
                              simple:
                                expression: "${variable.line}"
                        - to:
                            uri: file
                            parameters:
                              directoryName: rejects
                              fileName: "${file:name}"
                              fileExist: Append
                              appendChars: "\\\\n"
"""
BF_DONE = """              - filter:
                  expression:
                    simple:
                      expression: "${exchangeProperty.CamelSplitComplete}"
                  steps:
                    - log:
                        message: "Settlement ${file:name} done: ${exchangeProperty.CamelSplitSize} lines"
"""
# step 1 without the try: the steps of BF_READ one level up, directly in the split
bf_s1 = BF_PROVIDER + BF_FROM
bf_s2 = BF_PROVIDER + BF_FROM + BF_SPLIT + "".join(l[6:] + "\n" for l in BF_READ.splitlines())
bf_s3 = BF_PROVIDER + BF_FROM + BF_SPLIT + BF_LINE + BF_TRY
bf_s4 = bf_s3 + BF_DONE
EXAMPLES.append({
    "name": "route-batch-file", "route_file": BF, "props_file": "application.properties", "wait_seconds": 10,
    "seed": "route-batch-file", "steps_dir": NEW, "clear_dirs": ["inbox", "rejects"],
    "initial": {BF: bf_s1, "application.properties": DATA_DIR + "inbox,rejects\n"},
    "steps": [
        {"request": "Split each settlement file into its lines with streaming, as a file can be large, and skip the header line. Read each line with the CSV data format into a map with the columns paymentId, orderId, customer, amount and currency, and log each payment of 500 EUR or more as \"Large payment <paymentId> for <orderId>: <amount> EUR\", and nothing for the other payments.",
         "check": {"file_regex": "streaming: true",
                   "log_regex": ["Large payment PAY-000434 for ORD-1434: 1633.36 EUR", "Large payment PAY-000198 for ORD-1198: 659.64 EUR",
                                 "Large payment PAY-009672 for ORD-10672: 891.29 EUR"],
                   "log_not_regex": "Large payment PAY-\\d+ for ORD-\\d+: ([1-4]\\d\\d|\\d{1,2})\\.\\d\\d EUR", "errors_ok": True},
         "reference": {BF: bf_s2}},
        {"request": "Two lines of settlement-2026-11-10.csv have an amount that is not a number. Append each line that cannot be read, as it is in the file, to rejects/<file name>, one per line, and go on with the next line, so that a file with such lines still ends in inbox/done.",
         "check": {"files": {"rejects/settlement-2026-11-10.csv": "PAY-006117,ORD-7117,C-319,N/A,EUR\\r?\\nPAY-008840,ORD-9840,C-207,1O\\.50,EUR",
                             "inbox/done/settlement-2026-11-10.csv": "PAY-009999"},
                   "log_regex": "Large payment PAY-009672 for ORD-10672: 891.29 EUR"},
         "reference": {BF: bf_s3}},
        {"request": "When the whole file has been read, log \"Settlement <file name> done: <lines> lines\" with the number of payment lines in the file, the header not counted.",
         "check": {"log_regex": ["Settlement settlement-2026-11-09.csv done: 5000 lines", "Settlement settlement-2026-11-10.csv done: 5000 lines"]},
         "reference": {BF: bf_s4}},
    ]})


# ---------------------------------------------------------------- contracts/rest-code-first (REST DSL code first, json binding, probes)
# The answers are Java objects written by the json binding; error answers are JSON text (skipBindingOnErrorCode). Step 2
# adds a Java record (a restart compiles it); step 3 needs camel-openapi-java, which camel run does not add by itself
# for a code-first apiContextPath (the dependency applies on the restart).
RC = "rest-code-first.camel.yaml"
RC_LIST = '- route:\n    id: list-orders\n    from:\n      uri: direct\n      parameters:\n        name: list-orders\n      steps:\n        - setBody:\n            expression:\n              constant:\n                expression: "resource:file:orders.json"\n        - unmarshal:\n            json:\n              library: Jackson\n'
RC_GET = '- route:\n    id: get-order\n    from:\n      uri: direct\n      parameters:\n        name: get-order\n      steps:\n        - setBody:\n            expression:\n              constant:\n                expression: "resource:file:orders.json"\n        - unmarshal:\n            json:\n              library: Jackson\n        - setBody:\n            expression:\n              groovy:\n                expression: "body.find { it.orderId == headers.id }"\n        - filter:\n            expression:\n              simple:\n                expression: "${body} == null"\n            steps:\n              - setHeader:\n                  name: CamelHttpResponseCode\n                  expression:\n                    constant:\n                      expression: "404"\n              - setBody:\n                  expression:\n                    simple:\n                      expression: \'{"error": "unknown order ${header.id}"}\'\n'
RC_CREATE = '- route:\n    id: create-order\n    from:\n      uri: direct\n      parameters:\n        name: create-order\n      steps:\n        - choice:\n            when:\n              - expression:\n                  simple:\n                    expression: "${body.lines} == null || ${body.lines.isEmpty()}"\n                steps:\n                  - setHeader:\n                      name: CamelHttpResponseCode\n                      expression:\n                        constant:\n                          expression: "400"\n                  - setBody:\n                      expression:\n                        constant:\n                          expression: \'{"error": "an order needs at least one line"}\'\n            otherwise:\n              steps:\n                - log:\n                    message: "Order ${body.orderId} created with ${body.lines.size()} line(s)"\n                - setHeader:\n                    name: CamelHttpResponseCode\n                    expression:\n                      constant:\n                        expression: "201"\n'
RC_ORDER_JAVA = '/*\n * Licensed to the Apache Software Foundation (ASF) under one or more\n * contributor license agreements.  See the NOTICE file distributed with\n * this work for additional information regarding copyright ownership.\n * The ASF licenses this file to You under the Apache License, Version 2.0\n * (the "License"); you may not use this file except in compliance with\n * the License.  You may obtain a copy of the License at\n *\n *      http://www.apache.org/licenses/LICENSE-2.0\n *\n * Unless required by applicable law or agreed to in writing, software\n * distributed under the License is distributed on an "AS IS" BASIS,\n * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.\n * See the License for the specific language governing permissions and\n * limitations under the License.\n */\npackage camel.example;\n\nimport java.util.List;\n\n/**\n * An order of the shop, as the JSON of POST /orders binds to it: the REST DSL turns the request body into this record\n * (bindingMode json, type camel.example.Order), and the record back into JSON for the answer.\n */\npublic record Order(String orderId, String customer, String country, String status, List<Line> lines) {\n\n    /** One line of an order. */\n    public record Line(String sku, int qty, double price) {\n    }\n}\n'
def rc_conf(api):
    return "- restConfiguration:\n    bindingMode: json\n" + ("    apiContextPath: openapi\n" if api else "")
# step 4: what GET /orders/{id} answers, in the API description (without it Camel describes no body: "default": {})
RC_GET_DOC = ("        outType: camel.example.Order\n        responseMessage:\n          - code: \"200\"\n"
              "            message: The order\n            responseModel: camel.example.Order\n"
              "          - code: \"404\"\n            message: No order with that id\n")
def rc_rest(get_id, post, documented=False):
    s = ("- rest:\n    path: /orders\n    get:\n      - id: listOrders\n        description: All orders\n"
         "        to:\n          uri: direct:list-orders\n")
    if get_id:
        s += ("      - id: getOrder\n        path: \"/{id}\"\n        description: One order, by its id\n"
              + (RC_GET_DOC if documented else "") + "        to:\n          uri: direct:get-order\n")
    if post:
        s += ("    post:\n      - id: createOrder\n        description: Creates an order\n        type: camel.example.Order\n"
              "        to:\n          uri: direct:create-order\n")
    return s
def rc_state(get_id, post, api, documented=False):
    parts = [rc_conf(api), rc_rest(get_id, post, documented), RC_LIST] + ([RC_GET] if get_id else []) + ([RC_CREATE] if post else [])
    return "\n".join(parts)
RC_NEW = ('{"orderId": "ORD-1004", "customer": "C-482", "country": "DK", "status": "paid", '
          '"lines": [{"sku": "CAMEL-MUG", "qty": 1, "price": 9.5}]}')
RC_EMPTY = '{"orderId": "ORD-1005", "customer": "C-482", "country": "DK", "status": "paid", "lines": []}'
# step 4 (Claus, Dec 10): a Citrus contract test of GET /orders/{id} against the API description the app serves
# (openapi actions of Citrus: the response is validated against the schema of the operation). The description
# Camel generates says no body for the operation ("default": {}), so the test fails ("No response body is expected
# but one was found") until the REST DSL says what it answers: outType and responseMessage, or responseMessage with
# a responseModel. Citrus takes the path parameter id from the test variable of that name. The resources of camel:
# cli: run are relative to the folder of the integration, not to the test (../Order.java: "File does not exist").
# The reference passed with camel test run in 11 s (Dec 10), and fails with the step 3 route.
RC_TEST = "test/orders-api.citrus.it.yaml"
RC_T4 = 'name: orders-api-test\ndescription: GET /orders/{id} answers as the API description of the integration says\nvariables:\n  - name: id\n    value: ORD-1002\nactions:\n  - camel:\n      cli:\n        run:\n          integration:\n            name: "rest-code-first"\n            file: "../rest-code-first.camel.yaml"\n            systemProperties:\n              file: "../application.properties"\n          resources:\n            - "Order.java"\n  - camel:\n      cli:\n        verify:\n          integration: "rest-code-first"\n          logMessage: "Started list-orders"\n  - openapi:\n      specification: http://localhost:8080/openapi\n      client: http://localhost:8080\n      sendRequest:\n        operation: getOrder\n  - openapi:\n      specification: http://localhost:8080/openapi\n      client: http://localhost:8080\n      receiveResponse:\n        operation: getOrder\n        status: 200\n'
EXAMPLES.append({
    "name": "contracts-rest-code-first", "route_file": RC, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "contracts-rest-code-first", "steps_dir": NEW,
    "initial": {RC: rc_state(False, False, False), "application.properties": PORT_PROPS},
    "steps": [
        {"request": "Add GET /orders/{id} to the REST API: answer the order with that id from orders.json, or 404 with {\"error\": \"unknown order <id>\"}.",
         # the one order, not the list that holds it (r20: an answer of [{...}] matched)
         "check": {"file_regex": "\\{id\\}", "probes": [GET("/orders/ORD-1002", 200, "^\\s*\\{.*\"customer\":\"C-207\""), GET("/orders/ORD-9999", 404, "unknown order ORD-9999")]},
         "reference": {RC: rc_state(True, False, False)}},
        {"request": "Add POST /orders that binds the JSON of a new order with the json binding to a Java record camel.example.Order (orderId, customer, country, status and lines; each line has sku, qty and price). Answer 400 with {\"error\": \"an order needs at least one line\"} when the order has no lines; otherwise log \"Order ${body.orderId} created with ${body.lines.size()} line(s)\" and answer 201 with the order. A new Java class needs a restart of the integration to be compiled; it is restarted after your change.",
         # Claus, Nov 2: a class that works counts too (3 of the 5 r25 failures wrote one); the probes check the binding
         "check": {"files": {"Order.java": "(?:record|class) Order\\b"}, "probes": [POST("/orders", RC_NEW, 201, "\"orderId\":\"ORD-1004\""), POST("/orders", RC_EMPTY, 400, "at least one line")],
                   "log_regex": "Order ORD-1004 created with 1 line\\(s\\)"},
         "reference": {RC: rc_state(True, True, False), "Order.java": RC_ORDER_JAVA}, "restart": True},
        {"request": "Serve the API description that Camel generates from the REST operations at /openapi. The integration is restarted after your change.",
         "check": {"probes": [GET("/openapi", 200, "\"/orders/\\{id\\}\"")]},
         "reference": {RC: rc_state(True, True, True), "application.properties": PORT_PROPS + "camel.jbang.dependencies=camel:openapi-java\n"}, "restart": True},
        {"request": "The API description at /openapi must say what GET /orders/{id} answers: 200 with an Order (the record camel.example.Order), and 404 when there is no order with that id. Write a Citrus test in test/orders-api.citrus.it.yaml, in the Citrus YAML DSL, that runs the integration rest-code-first.camel.yaml with Order.java and application.properties, and checks the answer of GET /orders/ORD-1002 against that API description with the openapi actions of Citrus (the specification at http://localhost:8080/openapi, the operation getOrder). After your change the test is run with camel test run test/orders-api.citrus.it.yaml.",
         # the answers stay as they were with the binding of an outType; the test may not turn the schema validation off
         "check": {"test_run": RC_TEST, "probes": [GET("/orders/ORD-1002", 200, "^\\s*\\{.*\"customer\":\"C-207\""), GET("/orders/ORD-9999", 404, "unknown order ORD-9999")],
                   "files": {RC_TEST: "^(?![\\s\\S]*schemaValidation:\\s*false)[\\s\\S]*operation:\\s*[\"']?getOrder"},
                   "test_data": {RC_TEST: "ORD-1002"}},
         "reference": {RC: rc_state(True, True, True, True), RC_TEST: RC_T4}},
    ]})


# ---------------------------------------------------------------- ai/ticket-classifier (a local model in a route)
# The route's model is granite4:3b on the host Ollama, next to the agent's model (64 GB hold both). The model writes
# its own prompt, so the category of a ticket can differ: the checks accept any of the three, and the filed ticket in
# any category folder (a glob in files).
TC = "ticket-classifier.camel.yaml"
TC_PROPS = "ollama.base.url=http://localhost:11434\nollama.model=granite4:3b\n" + DATA_DIR + "tickets-out\n"
TC_BEANS = ("- beans:\n    - name: chatModel\n      type: dev.langchain4j.model.ollama.OllamaChatModel\n"
            "      builderClass: dev.langchain4j.model.ollama.OllamaChatModel$OllamaChatModelBuilder\n      builderMethod: build\n"
            "      properties:\n        baseUrl: \"{{ollama.base.url}}\"\n        modelName: \"{{ollama.model}}\"\n        temperature: 0.0\n\n")
FILE_TICKETS = "      uri: file\n      parameters:\n        directoryName: tickets\n        noop: true\n        sortBy: \"file:name\"\n"
def tc_ask(ind):
    i = " " * ind
    return (i + "- setVariable:\n" + i + "    name: prompt\n" + i + "    expression:\n" + i + "      simple:\n" + i + "        expression: >-\n"
            + i + "          You sort the support tickets of a web shop. Answer with one word only, the category of the\n"
            + i + "          ticket: shipping, billing or account. Ticket: ${body[text]}\n"
            + i + "- to:\n" + i + "    uri: langchain4j-chat\n" + i + "    parameters:\n" + i + "      chatId: tickets\n"
            + i + "      chatModel: \"#chatModel\"\n" + i + "    variableSend: prompt\n" + i + "    variableReceive: answer\n"
            + i + "- setVariable:\n" + i + "    name: category\n" + i + "    expression:\n" + i + "      simple:\n"
            + i + "        expression: \"${variable.answer.toLowerCase().replaceAll('[^a-z]', '')}\"\n")
TC_BREAKER = ("        - circuitBreaker:\n            resilience4jConfiguration:\n              timeoutEnabled: true\n              timeoutDuration: 60000\n"
              "            steps:\n" + tc_ask(14) + "            onFallback:\n              steps:\n                - setVariable:\n"
              "                    name: category\n                    expression:\n                      constant:\n                        expression: unknown\n")
TC_UNKNOWN = ("        - filter:\n            expression:\n              simple:\n                expression: \"${variable.category} not in 'shipping,billing,account'\"\n"
              "            steps:\n              - setVariable:\n                  name: category\n                  expression:\n                    constant:\n"
              "                      expression: unknown\n")
TC_FILE = (set_header("CamelFileName", "simple", "\"${variable.category}/${body[ticketId]}.json\"")
           + "        - marshal:\n            json:\n              library: Jackson\n"
           + "        - to:\n            uri: file\n            parameters:\n              directoryName: tickets-out\n")
TC_LOG = log("Ticket ${body[ticketId]} is ${variable.category}")
TC_RECEIVED = UNMARSHAL + log("Ticket ${body[ticketId]}: ${body[text]}")
tc_s1 = route("classify-tickets", FILE_TICKETS, TC_RECEIVED)
tc_s2 = TC_BEANS + route("classify-tickets", FILE_TICKETS, TC_RECEIVED + tc_ask(8) + TC_LOG)
tc_s3 = TC_BEANS + route("classify-tickets", FILE_TICKETS, TC_RECEIVED + tc_ask(8) + TC_UNKNOWN + TC_LOG + TC_FILE)
tc_s4 = TC_BEANS + route("classify-tickets", FILE_TICKETS, TC_RECEIVED + TC_BREAKER + TC_UNKNOWN + TC_LOG + TC_FILE)
TC_CATEGORY = "(?i)Ticket %s is (shipping|billing|account)\\b"
EXAMPLES.append({
    "name": "ai-ticket-classifier", "route_file": TC, "props_file": "application.properties", "wait_seconds": 20,
    "seed": "ai-ticket-classifier", "steps_dir": NEW, "clear_dirs": ["tickets-out"],
    "initial": {TC: tc_s1, "application.properties": TC_PROPS},
    "steps": [
        {"request": "Ask the local model for the category of each ticket: shipping, billing or account. Use the langchain4j-chat component with an Ollama chat model (dev.langchain4j.model.ollama.OllamaChatModel) for the model and base URL in application.properties. Keep the ticket as the body, the category in a variable category, and log \"Ticket ${body[ticketId]} is ${variable.category}\".",
         "check": {"file_regex": "langchain4j-chat", "log_regex": [TC_CATEGORY % "T-1", TC_CATEGORY % "T-3"]},
         "reference": {TC: tc_s2}},
        {"request": "File each ticket as JSON in tickets-out/<category>/<ticketId>.json, and in tickets-out/unknown/ when the category is not shipping, billing or account.",
         "check": {"files": {"tickets-out/*/T-1.json": "T-1", "tickets-out/*/T-3.json": "T-3"}, "log_regex": TC_CATEGORY % "T-2"},
         "reference": {TC: tc_s3}},
        {"request": "Put the call to the model in a circuit breaker with a timeout of 60 seconds; on fallback, the category is unknown.",
         "check": {"file_regex": "circuitBreaker", "file_regex2": "onFallback", "files": {"tickets-out/*/T-1.json": "T-1"},
                   "log_regex": TC_CATEGORY % "T-1"},
         "reference": {TC: tc_s4}},
    ]})


# ---------------------------------------------------------------- connect-service/sftp-transfer (the embedded SFTP server of camel infra)
# Claus, Nov 2: a file transfer as enterprises run it. The supplier puts its invoice batches on its SFTP server; the route
# downloads them, parses each batch, uploads a receipt, moves a batch that fails to failed and, in the last step, each
# processed batch to done. The server serves the folder it was started in, and infra_seed puts the batches of
# seed/_sftp-server/ there. They stay on the server (noop) until the last step, so every reload downloads them again,
# as the other examples read their files again. The broken batch is moved away at once (moveFailed): a noop consumer
# would retry a batch that fails on every poll.
ST = "sftp-transfer.camel.yaml"
ST_PROPS = ("# The SFTP server started by: camel infra run sftp\n"
            "sftp.host=localhost\nsftp.port=2222\nsftp.username=admin\nsftp.password=admin\n")
def sftp_params(directory, ind, extra=""):
    i = " " * ind
    return (i + "host: \"{{sftp.host}}\"\n" + i + "port: \"{{sftp.port}}\"\n" + i + "directoryName: " + directory + "\n"
            + i + "username: \"{{sftp.username}}\"\n" + i + "password: \"{{sftp.password}}\"\n"
            # the reference keeps the test server's host key out of ~/.ssh/known_hosts
            + i + "useUserKnownHostsFile: false\n" + extra)
def st_from(extra):
    return "      uri: sftp\n      parameters:\n" + sftp_params("invoices", 8, extra + "        sortBy: \"file:name\"\n")
ST_INBOX = "      uri: file\n      parameters:\n        directoryName: inbox\n        noop: true\n        sortBy: \"file:name\"\n"
ST_NOOP = "        noop: true\n        moveFailed: failed\n"
ST_DONE = "        move: done\n        moveFailed: failed\n"
ST_PARSE = ("        - unmarshal:\n            csv:\n              useMaps: true\n"
            "        - setVariable:\n            name: count\n            expression:\n              simple:\n"
            "                expression: \"${body.size()}\"\n"
            "        - setVariable:\n            name: total\n            expression:\n              groovy:\n"
            "                expression: \"body.sum { it.amount as BigDecimal }\"\n"
            + log("Batch ${file:name}: ${variable.count} invoices, total ${variable.total} EUR"))
ST_RECEIPT = ("        - setBody:\n            expression:\n              simple:\n"
              "                expression: \"Received ${variable.count} invoices, total ${variable.total} EUR\"\n"
              "        - to:\n            uri: sftp\n            parameters:\n"
              + sftp_params("receipts", 14, "              fileName: \"${file:name.noext}.txt\"\n"))
ST_DOWNLOADED = log("Downloaded ${file:name}")
st_s0 = route("invoice-batches", ST_INBOX, log("Received ${file:name}"))
st_s1 = route("invoice-batches", st_from("        noop: true\n"), ST_DOWNLOADED)
st_s2 = route("invoice-batches", st_from(ST_NOOP), ST_DOWNLOADED + ST_PARSE)
st_s3 = route("invoice-batches", st_from(ST_NOOP), ST_DOWNLOADED + ST_PARSE + ST_RECEIPT)
st_s4 = route("invoice-batches", st_from(ST_DONE), ST_DOWNLOADED + ST_PARSE + ST_RECEIPT)
# 77.90 as a BigDecimal sum, 77.9 as a double one: either is the total
ST_BATCHES = ["Batch invoices-2026-10-30\\.csv: 2 invoices, total 77\\.90? EUR",
              "Batch invoices-2026-10-31\\.csv: 3 invoices, total 82\\.90? EUR"]
EXAMPLES.append({
    "name": "connect-sftp-transfer", "route_file": ST, "props_file": "application.properties", "wait_seconds": 10,
    "seed": "connect-sftp-transfer", "infra": ["sftp"], "infra_seed": {"sftp": "_sftp-server"}, "steps_dir": NEW,
    "initial": {ST: st_s0, "application.properties": "# application properties\n"},
    "steps": [
        {"request": "The supplier now puts its invoice batches on its SFTP server. Connect to the SFTP server that camel infra started (host localhost, port 2222, user admin, password admin; it is a test server, so do not keep its host key: useUserKnownHostsFile false) and download the batches from its folder invoices instead of reading the local inbox. Leave the files on the server for now (noop), and log \"Downloaded ${file:name}\" instead of received.",
         # the batches are still on the server: a route that deleted or moved them took the next steps' files away
         "check": {"file_regex": "sftp", "log_regex": ["Downloaded invoices-2026-10-30\\.csv", "Downloaded invoices-2026-10-31\\.csv"],
                   "server_files": {"invoices/invoices-2026-10-30.csv": "INV-3001", "invoices/invoices-2026-10-31.csv": "INV-3003"}},
         "reference": {ST: st_s1, "application.properties": ST_PROPS}},
        {"request": "Parse each batch as CSV with a header line, one map per invoice. Keep the number of invoices in a variable count and the sum of the amount column in a variable total (a Groovy expression can sum it), and log \"Batch ${file:name}: ${variable.count} invoices, total ${variable.total} EUR\". The batch invoices-2026-11-01.csv has an amount that is not a number, so it fails: move a batch that fails to the folder failed on the server.",
         # the broken batch fails once per reload until it is moved away: its error is expected
         # the batch as it was in the file, not only its invoice id: an upload of Java's text of the parsed rows
         # ([{invoiceId=INV-3006, ...}]) passed q4g round 4 (Dec 2026); moveFailed moves the file as it is
         "check": {"log_regex": ST_BATCHES, "server_files": {"**/failed/invoices-2026-11-01.csv": "INV-3006,ORD-1006,n/a,EUR"},
                   "errors_ok": True},
         "reference": {ST: st_s2}},
        {"request": "Upload a receipt for each batch to the folder receipts on the server: a file named like the batch, but ending in .txt instead of .csv, with the text \"Received ${variable.count} invoices, total ${variable.total} EUR\".",
         "check": {"server_files": {"**/receipts/invoices-2026-10-30.txt": "Received 2 invoices, total 77\\.90? EUR",
                                    "**/receipts/invoices-2026-10-31.txt": "Received 3 invoices, total 82\\.90? EUR"}},
         "reference": {ST: st_s3}},
        {"request": "Stop leaving the processed batches on the server: move each batch to a folder done once it is processed, while a batch that fails still goes to failed.",
         # a log check would fail a model that wrote twice: the second reload finds no batches left to log
         "check": {"server_files": {"**/done/invoices-2026-10-30.csv": "INV-3001,ORD-1001,49\\.40,EUR",
                                    "**/done/invoices-2026-10-31.csv": "INV-3003,ORD-1003,53\\.45,EUR"},
                   "server_not_files": ["invoices/invoices-2026-10-30.csv", "invoices/invoices-2026-10-31.csv"]},
         "reference": {ST: st_s4}},
    ]})


# ---------------------------------------------------------------- contracts/soap-facade and soap-client (SOAP with the soap Kamelets)
# Claus, Nov 29: the SOAP examples of camel-jbang-examples#145 (issue #144). soap-source and soap-action come with
# camel-kamelets 4.24. In steps-new since Dec 10 2026: main has camel-kamelets-catalog-version 4.24.0 (#31650),
# so camel run and the MCP tools both have the soap Kamelets. The service is served at /services/orders on the
# integration's HTTP server; the probes post SOAP 1.1 envelopes.
SOAP_SET = NEW
SOAP_PROPS = "camel.server.port=8080\n"
SOAP_NS = "http://camel.apache.org/examples/shop"
WSSE_HEADER = ('<soap:Header><wsse:Security xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"'
               ' soap:mustUnderstand="1"><wsse:UsernameToken><wsse:Username>shop</wsse:Username><wsse:Password'
               ' Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordText">'
               'secret</wsse:Password></wsse:UsernameToken></wsse:Security></soap:Header>')
def soap_get_order(order_id, status, rx, token=False):
    env = ('<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">' + (WSSE_HEADER if token else "")
           + '<soap:Body><s:getOrder xmlns:s="' + SOAP_NS + '"><s:orderId>' + order_id + '</s:orderId></s:getOrder>'
           + '</soap:Body></soap:Envelope>')
    return {"method": "POST", "url": "http://localhost:8080/services/orders", "headers": {"Content-Type": "text/xml"},
            "body": env, "expect_status": status, "body_regex": rx}
SOAP_ORD_1002 = "<tns:customer>C-207</tns:customer>.*<tns:sku>CAMEL-MUG</tns:sku><tns:qty>3</tns:qty>"
SOAP_9999_FAULT = "<faultcode>soap:Client</faultcode><faultstring>Order ORD-9999 not found</faultstring>.*<orderNotFound"
SOAP_SECURITY_FAULT = "SecurityError"
def soap_source(extra=""):
    return ("      uri: kamelet:soap-source\n      parameters:\n        path: /orders\n        wsdlURL: orders.wsdl\n"
            "        bodyFormat: json\n" + extra)
SOAP_WSS_SOURCE = "        wsSecurityUsername: shop\n        wsSecurityPassword: secret\n"
SOAP_ORDER_ID = ("        - setVariable:\n            name: orderId\n            expression:\n              jq:\n"
                 "                expression: \".orderId\"\n                resultType: java.lang.String\n")
SOAP_TO_JSON_ORDER = ("{order: {orderId, customer, country, status, line: .lines}}")

SF = "soap-facade.camel.yaml"
SF_API = '''# The shop's order API of today: JSON over HTTP. GET /api/orders/{id} answers the order from orders.json, or 404.
- rest:
    path: /api/orders
    get:
      - id: getOrder
        path: "/{id}"
        description: One order, by its id
        to:
          uri: direct:get-order

- route:
    id: get-order
    from:
      uri: direct
      parameters:
        name: get-order
      steps:
        - setBody:
            expression:
              constant:
                expression: "resource:file:orders.json"
        - unmarshal:
            json:
              library: Jackson
        - setBody:
            expression:
              groovy:
                expression: "body.find { it.orderId == headers.id }"
        - choice:
            when:
              - expression:
                  simple:
                    expression: "${body} == null"
                steps:
                  - setHeader:
                      name: CamelHttpResponseCode
                      expression:
                        constant:
                          expression: "404"
                  - setBody:
                      expression:
                        simple:
                          expression: '{"error": "unknown order ${header.id}"}'
            otherwise:
              steps:
                - marshal:
                    json:
                      library: Jackson
'''
SF_LOG_REQUEST = log("SOAP getOrder: ${body}")
SF_FIXED = ("        - setBody:\n            expression:\n              constant:\n                expression: >-\n"
            "                  {\"order\": {\"orderId\": \"ORD-0000\", \"customer\": \"C-000\", \"country\": \"DK\", \"status\": \"paid\",\n"
            "                  \"line\": [{\"sku\": \"CAMEL-MUG\", \"qty\": 1, \"price\": 9.5}]}}\n")
SF_CALL_API = ("        - removeHeaders:\n            pattern: \"*\"\n"
               "        - toD:\n            uri: \"http://localhost:{{camel.server.port}}/api/orders/${variable.orderId}\"\n"
               "            parameters:\n              httpMethod: GET\n              throwExceptionOnFailure: false\n")
def sf_answer(ind):
    i = " " * ind
    return (i + "- setBody:\n" + i + "    expression:\n" + i + "      jq:\n" + i + "        expression: \"" + SOAP_TO_JSON_ORDER + "\"\n"
            + log("Order ${variable.orderId} answered from the order API", i))
SF_FAULT = ("        - choice:\n            when:\n              - expression:\n                  simple:\n"
            "                    expression: \"${header.CamelHttpResponseCode} == 404\"\n                steps:\n"
            + log("Order ${variable.orderId} not found: the client gets the fault orderNotFound", "                  ")
            + "                  - setHeader:\n                      name: SoapFault\n                      expression:\n"
            "                        simple:\n                          expression: \"Order ${variable.orderId} not found\"\n"
            "                  - setHeader:\n                      name: SoapFaultCode\n                      expression:\n"
            "                        constant:\n                          expression: Client\n"
            "                  - setBody:\n                      expression:\n                        simple:\n"
            "                          expression: '<orderNotFound xmlns=\"" + SOAP_NS + "\"><orderId>${variable.orderId}</orderId></orderNotFound>'\n"
            "            otherwise:\n              steps:\n" + sf_answer(16))
sf_s0 = route("soap-facade", soap_source(), SF_LOG_REQUEST + SF_FIXED)
sf_s1 = route("soap-facade", soap_source(), SF_LOG_REQUEST + SOAP_ORDER_ID + SF_CALL_API + sf_answer(8))
sf_s2 = route("soap-facade", soap_source(), SF_LOG_REQUEST + SOAP_ORDER_ID + SF_CALL_API + SF_FAULT)
sf_s3 = route("soap-facade", soap_source(SOAP_WSS_SOURCE), SF_LOG_REQUEST + SOAP_ORDER_ID + SF_CALL_API + SF_FAULT)
EXAMPLES.append({
    "name": "contracts-soap-facade", "route_file": SF, "props_file": "application.properties", "wait_seconds": 8,
    "seed": "contracts-soap-facade", "steps_dir": SOAP_SET,
    "initial": {SF: sf_s0, "orders-api.camel.yaml": SF_API, "application.properties": SOAP_PROPS},
    "steps": [
        {"request": "The SOAP service of orders.wsdl answers getOrder with a fixed order. Answer it from the order API of this integration instead (GET /api/orders/{id}, on the same port): take the orderId of the request, call the API, and answer its order as getOrderResponse of the WSDL describes it (the API calls the lines lines, the WSDL calls each one line). Log \"Order ${variable.orderId} answered from the order API\".",
         "check": {"probes": [soap_get_order("ORD-1002", 200, SOAP_ORD_1002)], "log_regex": "Order ORD-1002 answered from the order API"},
         "reference": {SF: sf_s1}},
        {"request": "An order that the order API does not have (it answers 404) must get the fault orderNotFound that the WSDL declares for getOrder, with the text \"Order <orderId> not found\" and the fault code Client. Log \"Order ${variable.orderId} not found: the client gets the fault orderNotFound\".",
         "check": {"probes": [soap_get_order("ORD-9999", 500, SOAP_9999_FAULT), soap_get_order("ORD-1002", 200, SOAP_ORD_1002)],
                   "log_regex": "Order ORD-9999 not found: the client gets the fault orderNotFound"},
         "reference": {SF: sf_s2}},
        {"request": "Only callers that send a WS-Security UsernameToken with the user shop and the password secret may call the service now.",
         "check": {"probes": [soap_get_order("ORD-1002", 500, SOAP_SECURITY_FAULT), soap_get_order("ORD-1002", 200, SOAP_ORD_1002, token=True)]},
         "reference": {SF: sf_s3}},
    ]})

SC = "order-status.camel.yaml"
SC_SERVICE = '''# Stands in for the shop's old order service: soap-source serves getOrder from the WSDL, and answers from orders.json,
# or with the fault orderNotFound for an order it does not have.
''' + route("order-service", soap_source("{wss}"), SOAP_ORDER_ID + '''        - setBody:
            expression:
              constant:
                expression: "resource:file:orders.json"
        - unmarshal:
            json:
              library: Jackson
        - setBody:
            expression:
              groovy:
                expression: "body.find { it.orderId == variables.orderId }"
        - choice:
            when:
              - expression:
                  simple:
                    expression: "${body} == null"
                steps:
                  - setHeader:
                      name: SoapFault
                      expression:
                        simple:
                          expression: "Order ${variable.orderId} not found"
                  - setHeader:
                      name: SoapFaultCode
                      expression:
                        constant:
                          expression: Client
                  - setBody:
                      expression:
                        simple:
                          expression: '<orderNotFound xmlns="''' + SOAP_NS + '''"><orderId>${variable.orderId}</orderId></orderNotFound>'
            otherwise:
              steps:
                - marshal:
                    json:
                      library: Jackson
                - setBody:
                    expression:
                      jq:
                        expression: "''' + SOAP_TO_JSON_ORDER + '''"
''')
SC_TIMER = ("      uri: timer\n      parameters:\n        timerName: order-status\n        repeatCount: 1\n        delay: 3000\n")
def sc_action(ind, fault, wss):
    i = " " * ind
    return (i + "- to:\n" + i + "    uri: kamelet:soap-action\n" + i + "    parameters:\n"
            + i + "      address: \"http://localhost:{{camel.server.port}}/services/orders\"\n"
            + i + "      wsdlURL: orders.wsdl\n" + i + "      operation: getOrder\n" + i + "      bodyFormat: json\n"
            + (i + "      faultAsBody: true\n" if fault else "")
            + (i + "      wsSecurityUsername: shop\n" + i + "      wsSecurityPassword: \"{{order.service.password}}\"\n" if wss else ""))
SC_STATUS_LOG = "Order ${variable.orderId} for customer ${variable.order[customer]} is ${variable.order[status]}, with ${variable.order[line].size()} line(s)"
def sc_status(ind):
    i = " " * ind
    return (i + "- setVariable:\n" + i + "    name: order\n" + i + "    expression:\n" + i + "      jq:\n"
            + i + "        expression: \".order\"\n" + i + "        resultType: java.util.Map\n" + log(SC_STATUS_LOG, i))
def sc_split(ids, inner):
    return ("        - setBody:\n            expression:\n              constant:\n                expression: \"" + ids + "\"\n"
            "        - split:\n            expression:\n              tokenize:\n                token: \",\"\n            steps:\n"
            "              - setVariable:\n                  name: orderId\n                  expression:\n                    simple:\n"
            "                      expression: \"${body}\"\n"
            "              - setBody:\n                  expression:\n                    simple:\n"
            "                      expression: '{\"orderId\": \"${variable.orderId}\"}'\n" + inner)
def sc_fault_choice(wss):
    return (sc_action(14, True, wss) + "              - choice:\n                  when:\n                    - expression:\n"
            "                        simple:\n                          expression: \"${header.SoapFault} != null\"\n"
            "                      steps:\n"
            + log("Order ${variable.orderId}: the order service answered with the fault: ${header.SoapFault}", "                        ")
            + "                  otherwise:\n                    steps:\n" + sc_status(22))
sc_s0 = route("order-status", SC_TIMER,
              "        - setBody:\n            expression:\n              constant:\n                expression: '{\"orderId\": \"ORD-1001\"}'\n"
              + sc_action(8, False, False) + log("Order status: ${body}"))
sc_s1 = route("order-status", SC_TIMER, sc_split("ORD-1001,ORD-1002,ORD-1003", sc_action(14, False, False) + sc_status(14)))
sc_s2 = route("order-status", SC_TIMER, sc_split("ORD-1001,ORD-1002,ORD-1003,ORD-1004", sc_fault_choice(False)))
sc_s3 = route("order-status", SC_TIMER, sc_split("ORD-1001,ORD-1002,ORD-1003,ORD-1004", sc_fault_choice(True)))
SC_LINES = ["Order ORD-1001 for customer C-482 is paid, with 2 line\\(s\\)", "Order ORD-1002 for customer C-207 is paid, with 1 line\\(s\\)",
            "Order ORD-1003 for customer C-134 is pending, with 3 line\\(s\\)"]
SC_FAULT = "Order ORD-1004: the order service answered with the fault: Order ORD-1004 not found"
EXAMPLES.append({
    "name": "contracts-soap-client", "route_file": SC, "props_file": "application.properties", "wait_seconds": 12,
    "seed": "contracts-soap-client", "steps_dir": SOAP_SET,
    "initial": {SC: sc_s0, "order-service.camel.yaml": SC_SERVICE.replace("{wss}", ""), "application.properties": SOAP_PROPS},
    "steps": [
        {"request": "The status check asks the order service about one order. Check the orders ORD-1001, ORD-1002 and ORD-1003 instead, one getOrder call each, and log \"" + SC_STATUS_LOG.replace("${variable.order[customer]}", "<customer>").replace("${variable.order[status]}", "<status>").replace("${variable.order[line].size()}", "<number of lines>").replace("${variable.orderId}", "<orderId>") + "\" for each.",
         "check": {"log_regex": SC_LINES},
         "reference": {SC: sc_s1}},
        {"request": "Also check ORD-1004, which the order service does not have. Its fault must not fail the message: log \"Order <orderId>: the order service answered with the fault: <the text of the fault>\" and go on with the next order.",
         "check": {"log_regex": SC_LINES + [SC_FAULT]},
         "reference": {SC: sc_s2}},
        {"request": "The order service must require a WS-Security UsernameToken with the user shop and the password secret now, and the status check must send it, with the password in application.properties as order.service.password.",
         "check": {"files": {"order-service.camel.yaml": "wsSecurityPassword", SC: "wsSecurityPassword"},
                   "props_regex": "order\\.service\\.password\\s*=\\s*secret", "log_regex": SC_LINES + [SC_FAULT]},
         "reference": {SC: sc_s3, "order-service.camel.yaml": SC_SERVICE.replace("{wss}", SOAP_WSS_SOURCE),
                       "application.properties": SOAP_PROPS + "order.service.password=secret\n"}},
    ]})


# ---------------------------------------------------------------- connect-aws-s3-sqs (S3 and SQS on the emulator of camel infra run aws)
# Claus, Nov 2: the order files go to an S3 bucket; a route takes each new object and sends an event with the order id
# to an SQS queue; another route consumes the queue; and the processed objects are archived. `camel infra run aws s3`
# starts Floci, an AWS emulator with S3, SQS and more in one container on http://localhost:4566. The probes read the
# bucket and the queue over its HTTP API, which answers requests without a signature: ListObjectsV2, and a
# ReceiveMessage with VisibilityTimeout 0, which leaves the messages on the queue. An S3 object arrives as a stream.
AS = "aws-orders.camel.yaml"
AS_PROPS = ("# The AWS services started by: camel infra run aws s3\n"
            "camel.component.aws2-s3.access-key=accesskey\ncamel.component.aws2-s3.secret-key=secretkey\n"
            "camel.component.aws2-s3.region=us-east-1\ncamel.component.aws2-s3.override-endpoint=true\n"
            "camel.component.aws2-s3.uri-endpoint-override=http://localhost:4566\n")
AS_PROPS_SQS = AS_PROPS + AS_PROPS.split("\n", 1)[1].replace("aws2-s3", "aws2-sqs")
AS_UPLOAD = ("        - to:\n            uri: aws2-s3\n            parameters:\n              bucketNameOrArn: orders\n"
             "              autoCreateBucket: true\n              keyName: \"${file:name}\"\n")
def as_new_objects(archive):
    frm = "      uri: aws2-s3\n      parameters:\n        bucketNameOrArn: orders\n" + (
        "        moveAfterRead: true\n        destinationBucket: orders-archive\n        autoCreateBucket: true\n" if archive else "")
    return route("new-objects", frm,
                 "        - setVariable:\n            name: orderId\n            expression:\n              jsonpath:\n"
                 "                expression: \"$.orderId\"\n"
                 "        - setBody:\n            expression:\n              simple:\n"
                 "                expression: '{\"orderId\": \"${variable.orderId}\", \"object\": \"${header.CamelAwsS3Key}\"}'\n"
                 "        - to:\n            uri: aws2-sqs\n            parameters:\n              queueNameOrArn: order-events\n"
                 "              autoCreateQueue: true\n"
                 + log("Event for ${variable.orderId} sent to the queue order-events"))
AS_EVENTS = route("order-events", "      uri: aws2-sqs\n      parameters:\n        queueNameOrArn: order-events\n        autoCreateQueue: true\n",
                  UNMARSHAL + log("Event received for ${body[orderId]} (object ${body[object]})"))
as_s0 = route("incoming-orders", FILE_ORDERS, log("Order file ${file:name} received"))
as_s1 = route("incoming-orders", FILE_ORDERS, AS_UPLOAD + log("Uploaded ${file:name} to the bucket orders"))
as_s2 = as_s1 + "\n" + as_new_objects(False)
as_s3 = as_s2 + "\n" + AS_EVENTS
as_s4 = as_s1 + "\n" + as_new_objects(True) + "\n" + AS_EVENTS
AWS = "http://localhost:4566"
S3_LIST = lambda bucket, key: {"method": "GET", "url": AWS + "/" + bucket + "?list-type=2", "expect_status": 200,
                               "body_regex": "<Key>" + key.replace(".", "\\.") + "</Key>"}
# the event as the queue holds it: the message body is a JSON string inside the JSON answer, its quotes escaped
SQS_PEEK = lambda rx: {"method": "POST", "url": AWS + "/", "expect_status": 200, "body_regex": rx,
                       "headers": {"Content-Type": "application/x-amz-json-1.0", "X-Amz-Target": "AmazonSQS.ReceiveMessage"},
                       "body": json.dumps({"QueueUrl": AWS + "/000000000000/order-events", "MaxNumberOfMessages": 10,
                                           "VisibilityTimeout": 0})}
# the checkpoint empties the queue: messages that a model's earlier try could not write as JSON would make the next
# step's consumer fail on them, again after every visibility timeout (awsm1, steps 3 and 4)
SQS_PURGE = {"method": "POST", "url": AWS + "/", "note": "(purge the queue order-events)",
             "headers": {"Content-Type": "application/x-amz-json-1.0", "X-Amz-Target": "AmazonSQS.PurgeQueue"},
             "body": json.dumps({"QueueUrl": AWS + "/000000000000/order-events"})}
EXAMPLES.append({
    "name": "connect-aws-s3-sqs", "route_file": AS, "props_file": "application.properties", "wait_seconds": 15,
    "seed": "connect-aws-s3-sqs", "infra": ["aws s3"], "checkpoint_requests": [SQS_PURGE], "steps_dir": NEW,
    "initial": {AS: as_s0, "application.properties": "# application properties\n"},
    "steps": [
        {"request": "Connect to the AWS services that camel infra started: endpoint override http://localhost:4566, region us-east-1, access key accesskey, secret key secretkey. Upload each order file to the S3 bucket orders, with the file name as the object key, and create the bucket if it does not exist. Log \"Uploaded ${file:name} to the bucket orders\" instead of received. The integration is restarted after your change, so new connection settings apply.",
         # a reload does not apply camel.component.* properties to a component that exists already: a first try
         # without them would keep the component without its endpoint, so the step restarts, as jms step 1 does
         "check": {"file_regex": "aws2-s3", "log_regex": ["Uploaded order-1001\\.json to the bucket orders", "Uploaded order-1003\\.json to the bucket orders"],
                   "probes": [S3_LIST("orders", "order-1001.json")]},
         "reference": {AS: as_s1, "application.properties": AS_PROPS}, "restart": True},
        {"request": "Add a route new-objects that consumes the new objects of the bucket orders; for now the consumer may delete each object after reading it. Read the order id from the JSON of the object into a variable orderId, send the event {\"orderId\": \"<order id>\", \"object\": \"<object key>\"} as JSON text to the SQS queue order-events (create the queue if it does not exist), and log \"Event for ${variable.orderId} sent to the queue order-events\". The integration is restarted after your change, so new connection settings apply.",
         "check": {"file_regex": "aws2-sqs", "log_regex": ["Event for ORD-1001 sent to the queue order-events", "Event for ORD-1003 sent to the queue order-events"],
                   "probes": [SQS_PEEK(r'\\"orderId\\":\s*\\"ORD-100[123]\\"'), SQS_PEEK(r'\\"object\\":\s*\\"order-100[123]\.json\\"')]},
         "reference": {AS: as_s2, "application.properties": AS_PROPS_SQS}, "restart": True},
        {"request": "Add a route order-events that consumes the queue order-events, unmarshals the event from JSON and logs \"Event received for ${body[orderId]} (object ${body[object]})\".",
         "check": {"log_regex": ["Event received for ORD-1001 \\(object order-1001\\.json\\)", "Event received for ORD-1003 \\(object order-1003\\.json\\)"]},
         "reference": {AS: as_s3}},
        {"request": "Keep the processed orders: instead of only deleting each object of the bucket orders after it is read, move it to the bucket orders-archive, and create that bucket if it does not exist.",
         "check": {"file_regex": "orders-archive", "probes": [S3_LIST("orders-archive", "order-1001.json"), S3_LIST("orders-archive", "order-1003.json")]},
         "reference": {AS: as_s4}},
    ]})


# ---------------------------------------------------------------- test/citrus-orders (a Citrus YAML test, run with camel test run)
# Claus, Nov 2: the model writes the Citrus test of a working order API, as the tests of camel-jbang-examples are written
# (test/<name>.citrus.it.yaml: camel jbang run, camel jbang verify of a log line, http client cases). The test_run check
# runs `camel test run` in the project; the harness stops the app in dev mode around it, since the test starts the
# integration itself on the same port. The project starts with the sample test of `camel test init`: camel_write_file
# validates every .yaml file as Camel YAML DSL and refuses a new Citrus test ("object found, array expected"), while it
# lets a write to an existing file through when the file had that problem before.
CO = "orders.camel.yaml"
CO_TEST = "test/orders.citrus.it.yaml"
CO_SAMPLE_TEST = ("name: orders.citrus.it\nauthor: Citrus\nstatus: FINAL\ndescription: Sample test in YAML\nvariables:\n"
                  "  - name: message\n    value: Citrus rocks!\nactions:\n  - echo:\n      message: \"${message}\"\n")
CO_REST = ("- rest:\n    path: /orders\n    post:\n      - id: createOrder\n        description: Creates an order\n"
           "        to:\n          uri: direct:create-order\n")
def co_reject(cond, error, ind="              "):
    i = ind
    return (i + "- expression:\n" + i + "    simple:\n" + i + "      expression: \"" + cond + "\"\n" + i + "  steps:\n"
            + set_header("CamelHttpResponseCode", "constant", "\"400\"", i + "    ")
            + i + "    - setBody:\n" + i + "        expression:\n" + i + "          constant:\n"
            + i + "            expression: '{\"error\": \"" + error + "\"}'\n")
def co_state(lines_rule):
    steps = (UNMARSHAL + set_var("orderId", "${body[orderId]}") + CT_JSON
             + "        - choice:\n            when:\n" + co_reject("${body[customer]} == null", "an order needs a customer")
             + (co_reject("${body[lines]} == null || ${body[lines].isEmpty()}", "an order needs at least one line") if lines_rule else "")
             + "            otherwise:\n              steps:\n"
             + log("Order ${variable.orderId} accepted for ${body[customer]} with ${body[lines].size()} line(s)", "                ")
             + set_header("CamelHttpResponseCode", "constant", "\"201\"", "                ")
             + "                - setBody:\n                    expression:\n                      simple:\n"
             + "                        expression: '{\"orderId\": \"${variable.orderId}\", \"status\": \"accepted\"}'\n")
    return CO_REST + "\n" + route("create-order", DIRECT("create-order"), steps)
def citrus_http(method_path, body, status, error):
    return ("  - http:\n      client: \"http://localhost:8080\"\n      sendRequest:\n        " + method_path[0] + ":\n"
            "          path: \"" + method_path[1] + "\"\n          contentType: \"application/json\"\n          body:\n" + body
            + "  - http:\n      client: \"http://localhost:8080\"\n      receiveResponse:\n        response:\n"
            "          status: \"" + status + "\"\n"
            + ("        validate:\n          - jsonPath:\n              - expression: \"$.error\"\n"
               "                value: \"" + error + "\"\n" if error else ""))
CO_T1 = ("name: orders-test\ndescription: The order API accepts the sample order and logs it\nactions:\n"
         "  - camel:\n      cli:\n        run:\n          integration:\n            name: \"orders\"\n"
         "            file: \"../orders.camel.yaml\"\n            systemProperties:\n              file: \"../application.properties\"\n"
         "  - camel:\n      cli:\n        verify:\n          integration: \"orders\"\n          logMessage: \"(orders) started\"\n"
         + citrus_http(("POST", "/orders"), "            resource:\n              file: \"../sample-order.json\"\n", "201", None)
         + "  - camel:\n      cli:\n        verify:\n          integration: \"orders\"\n"
         "          logMessage: \"Order ORD-1001 accepted for C-482 with 2 line(s)\"\n")
CO_T2 = CO_T1 + citrus_http(("POST", "/orders"), "            data: '{\"orderId\": \"ORD-1002\", \"country\": \"DE\", \"lines\": [{\"sku\": \"CAMEL-MUG\", \"qty\": 3, \"price\": 9.50}]}'\n",
                            "400", "an order needs a customer")
CO_T3 = CO_T2 + citrus_http(("POST", "/orders"), "            data: '{\"orderId\": \"ORD-1003\", \"customer\": \"C-134\", \"country\": \"US\", \"lines\": []}'\n",
                            "400", "an order needs at least one line")
CO_EMPTY = '{"orderId": "ORD-1003", "customer": "C-134", "country": "US", "lines": []}'
CO_GOOD = '{"orderId": "ORD-1004", "customer": "C-482", "country": "DK", "lines": [{"sku": "CAMEL-MUG", "qty": 1, "price": 9.5}]}'
EXAMPLES.append({
    "name": "test-citrus-orders", "route_file": CO, "props_file": "application.properties", "wait_seconds": 4,
    "seed": "test-citrus-orders", "steps_dir": NEW,
    "initial": {CO: co_state(False), "application.properties": PORT_PROPS, CO_TEST: CO_SAMPLE_TEST},
    "steps": [
        {"request": "Write a Citrus test for the order API in test/orders.citrus.it.yaml, in the Citrus YAML DSL (camel test init made a sample test there). The test runs the integration orders.camel.yaml with application.properties, posts the sample order sample-order.json to POST /orders, and verifies that the integration logs \"Order ORD-1001 accepted for C-482 with 2 line(s)\". After your change the test is run with camel test run test/orders.citrus.it.yaml.",
         # the sample test passes too: the test must verify the log line (logMessage, as the Citrus camel jbang verify
         # action names it), and pass. The order id and customer may be Citrus test variables (q4in-5, -6, -8: variables
         # orderId and customer, logMessage "Order ${orderId} accepted for ${customer} ..."; the test passed)
         "check": {"test_run": CO_TEST, "files": {CO_TEST: "logMessage:\\s*[\"']?Order (ORD-1001|\\$\\{\\w+\\}) accepted for (C-482|\\$\\{\\w+\\}) with 2 line\\(s\\)"}},
         "reference": {CO_TEST: CO_T1}},
        {"request": "Add an HTTP case to the test: an order without a customer gets the answer 400 with {\"error\": \"an order needs a customer\"}.",
         # the expected error may be in the test or in a file that the test reads (q4fn-1..4 wrote it to
         # ../expected-error-response.json and checked the response with resource: file:; the test passed)
         "check": {"test_run": CO_TEST, "files": {CO_TEST: "\\b400\\b"},
                   "test_data": {CO_TEST: "an order needs a customer"}},
         "reference": {CO_TEST: CO_T2}},
        {"request": "An order with no lines is accepted today (201), which is a bug. Work test first: add a case to the test where an order whose lines are empty gets the answer 400 with {\"error\": \"an order needs at least one line\"}, then fix the route so that the test passes.",
         # the empty order may be in the test or in a file under test/ that the test reads, as the test of step 1 reads
         # sample-order.json (r28n-5, -6 and -7 wrote test/empty-lines-order.json; the test passed)
         "check": {"test_run": CO_TEST, "file_regex": "at least one line",
                   "files": {CO_TEST: "an order needs at least one line"},
                   "test_data": {CO_TEST: "\"lines\"\\s*:\\s*\\[\\s*\\]"},
                   "probes": [POST("/orders", CO_EMPTY, 400, "an order needs at least one line"), POST("/orders", CO_GOOD, 201, "accepted")]},
         "reference": {CO: co_state(True), CO_TEST: CO_T3}},
    ]})


# ---------------------------------------------------------------- transform/order-mapping (data mapping: shapes, namespaces, XSD)
# Dec 19 2026 (Claus: a data mapping example for the new tools camel_eval_dataformat and the shape/path notes of
# camel_eval_expression, CAMEL-24908 and its split). The traps: an order file is a JSON array with ONE order (a List
# of one Map, step 1); the stock XML has a default namespace, which a plain xpath misses (step 3); the XML shipment
# must validate against shipment.xsd, one <parcel> per parcel (lines vs line, step 4); a change request on the
# mapping (step 5). The orders: 1001 = 3 x 12.50 + 1 x 20.00 = 57.50; 1002 = 0 x 9.95 + 2 x 12.50 = 25.00 (the qty 0
# line goes in step 5); 1003 = 4 x 19.99 = 79.96.
OM = "order-mapping.camel.yaml"
OM_FROM = r"""- route:
    id: orders
    from:
      uri: file
      parameters:
        directoryName: orders
        noop: true
        include: ".*\\.json"
        sortBy: "file:name"
      steps:
        - log:
            message: "Order file ${file:name} received"
"""
OM_READ = r"""        - unmarshal:
            json:
              library: Jackson
        - setBody:
            expression:
              groovy:
                expression: "body[0]"
        - setVariable:
            name: orderId
            expression:
              simple:
                expression: "${body[orderId]}"
        - setVariable:
            name: total
            expression:
              groovy:
                expression: "String.format(Locale.ROOT, '%.2f', body.items.sum { it.qty * it.price })"
        - log:
            message: "Order ${variable.orderId} for ${body[customer][name]}: ${body[items].size()} item(s), total ${variable.total} EUR"
"""
def om_map(step5):
    parcels = "body.items.findAll { it.qty > 0 }.collect { [sku: it.sku, count: it.qty] }" if step5 else "body.items.collect { [sku: it.sku, count: it.qty] }"
    total = ", total: body.items.sum { it.qty * it.price }.round(2)" if step5 else ""
    return ("        - setVariable:\n            name: shipment\n            expression:\n              groovy:\n"
            "                expression: \"[shipmentRef: body.orderId, recipient: [customerNo: body.customer.id, name: body.customer.name], parcels: "
            + parcels + total + "]\"\n")
OM_JSON = r"""        - setBody:
            expression:
              simple:
                expression: "${variable.shipment}"
        - marshal:
            json:
              library: Jackson
        - to:
            uri: file
            parameters:
              directoryName: outbox
              fileName: "${variable.orderId}.json"
"""
OM_XML = r"""        - setBody:
            expression:
              simple:
                expression: "${variable.shipment}"
        - setBody:
            expression:
              groovy:
                expression: |-
                  "<shipment><shipmentRef>${body.shipmentRef}</shipmentRef><recipient><customerNo>${body.recipient.customerNo}</customerNo><name>${body.recipient.name}</name></recipient>" + body.parcels.collect { "<parcel><sku>${it.sku}</sku><count>${it.count}</count></parcel>" }.join() + "</shipment>"
        - to:
            uri: validator:file:shipment.xsd
        - to:
            uri: file
            parameters:
              directoryName: outbox
              fileName: "${variable.orderId}.xml"
"""
OM_STOCK = r"""- route:
    id: stock-levels
    from:
      uri: file
      parameters:
        directoryName: stock
        noop: true
        include: ".*\\.xml"
      steps:
        - split:
            expression:
              xpath:
                expression: "/s:stock/s:item"
                namespace:
                  - key: s
                    value: "urn:acme:stock"
            steps:
              - setVariable:
                  name: sku
                  expression:
                    xpath:
                      expression: "/*/@sku"
                      resultType: java.lang.String
              - setVariable:
                  name: available
                  expression:
                    xpath:
                      expression: "/*/*[local-name()='available']/text()"
                      resultType: java.lang.String
              - log:
                  message: "Stock ${variable.sku}: ${variable.available} available"
"""
def om_json_rx(order, customer, name, parcels):
    rx = r'(?s)(?=.*"shipmentRef"\s*:\s*"' + order + r'")(?=.*"customerNo"\s*:\s*"' + customer + r'")(?=.*"name"\s*:\s*"' + name + r'")(?=.*"parcels"\s*:\s*\[)'
    for sku, n in parcels:
        rx += r'(?=.*"sku"\s*:\s*"' + sku + r'"\s*,\s*"count"\s*:\s*' + str(n) + r'\b)'
    return rx
def om_xml_rx(order, customer, parcels):
    rx = r"(?s)<shipmentRef>" + order + r"</shipmentRef>.*<customerNo>" + customer + r"</customerNo>"
    for sku, n in parcels:
        rx += r".*<parcel>\s*<sku>" + sku + r"</sku>\s*<count>" + str(n) + r"</count>\s*</parcel>"
    return rx
om_s1 = OM_FROM + OM_READ
om_s2 = om_s1 + om_map(False) + OM_JSON
om_s3 = om_s2 + "\n" + OM_STOCK
om_s4 = OM_FROM + OM_READ + om_map(False) + OM_JSON + OM_XML + "\n" + OM_STOCK
om_s5 = OM_FROM + OM_READ + om_map(True) + OM_JSON + OM_XML + "\n" + OM_STOCK
EXAMPLES.append({
    "name": "transform-order-mapping", "route_file": OM, "props_file": "application.properties", "wait_seconds": 10,
    "seed": "transform-order-mapping", "steps_dir": NEW, "clear_dirs": ["outbox"],
    "initial": {OM: OM_FROM, "application.properties": DATA_DIR + "outbox\n"},
    "steps": [
        {"request": "Each order file in orders/ holds a JSON array with one order. For each file, log \"Order <orderId> for <customer name>: <number of items> item(s), total <total> EUR\", where the total is the sum of qty times price of the items, with two decimals.",
         "check": {"log_regex": ["Order ORD-1001 for Nordic Mugs ApS: 2 item\\(s\\), total 57\\.50 EUR",
                                 "Order ORD-1002 for Desert Gear GmbH: 2 item\\(s\\), total 25\\.00 EUR",
                                 "Order ORD-1003 for Oasis Shop: 1 item\\(s\\), total 79\\.96 EUR"]},
         "reference": {OM: om_s1}},
        {"request": "Write a shipment for the courier to outbox/<orderId>.json for each order, as JSON: {\"shipmentRef\": <orderId>, \"recipient\": {\"customerNo\": <customer id>, \"name\": <customer name>}, \"parcels\": [one {\"sku\": <sku>, \"count\": <qty>} per item]}.",
         "check": {"files": {"outbox/ORD-1001.json": om_json_rx("ORD-1001", "C-482", "Nordic Mugs ApS", [("CAMEL-MUG", 3), ("CAMEL-TSHIRT", 1)]),
                             "outbox/ORD-1003.json": om_json_rx("ORD-1003", "C-134", "Oasis Shop", [("CAMEL-TSHIRT", 4)])}},
         "reference": {OM: om_s2}},
        {"request": "The warehouse puts stock files in stock/, as XML (see stock/stock-2026-12-19.xml). Add a route stock-levels that reads them, keeps the files where they are, and logs \"Stock <sku>: <available> available\" for each item.",
         "check": {"log_regex": ["Stock CAMEL-MUG: 42 available", "Stock CAMEL-TSHIRT: 120 available", "Stock CAMEL-CAP: 0 available"]},
         "reference": {OM: om_s3}},
        {"request": "The customs system wants the shipment as XML too: write it to outbox/<orderId>.xml in the format of shipment.xsd (in the project), and validate each document against shipment.xsd before it is written.",
         "check": {"file_regex": "validator",
                   "files": {"outbox/ORD-1001.xml": om_xml_rx("ORD-1001", "C-482", [("CAMEL-MUG", 3), ("CAMEL-TSHIRT", 1)]),
                             "outbox/ORD-1003.xml": om_xml_rx("ORD-1003", "C-134", [("CAMEL-TSHIRT", 4)])}},
         "reference": {OM: om_s4}},
        {"request": "The courier and the customs system want no parcel for an item with qty 0, in the JSON and in the XML shipment. The JSON shipment also gets a field total with the order total, as a number.",
         "check": {"files": {"outbox/ORD-1002.json": r'(?s)^(?!.*CAMEL-CAP)(?=.*"sku"\s*:\s*"CAMEL-MUG"\s*,\s*"count"\s*:\s*2\b)(?=.*"total"\s*:\s*25(\.0+)?[\s,}])',
                             "outbox/ORD-1002.xml": r"(?s)^(?!.*CAMEL-CAP).*<parcel>\s*<sku>CAMEL-MUG</sku>\s*<count>2</count>\s*</parcel>",
                             "outbox/ORD-1001.json": r'"total"\s*:\s*57\.50?[\s,}]'}},
         "reference": {OM: om_s5}},
    ]})


# ---------------------------------------------------------------- fail-well/fix-broken (find and fix bugs from symptoms)
# Dec 19 2026 (Claus: "yes build the fix a broken integration example"). Every other example asks the model to build;
# here the project starts with four bugs, and each step gives only the symptom a user sees. The bugs come from the
# nights: (1) a jsonpath to a field that is not there (PathNotFoundException for every order); (2) a request-reply to
# the stock service replaces the order body (q4p jms s2): the log line after it fails; (3) an onException without
# handled (q4o batch s2): the reject is written, but the order still fails with an error; (4) a file filter that
# never matches (silent: no log, no error). Step k's reference has bugs 1..k fixed. ORD-1004 has the total N/A.
# The provider route copies samples/ into inbox/, and intake moves each file to done/ or failed/: with noop: true a
# failed file was polled again every 500 ms, and the errors of the old version reached the reference of step 3.
FB = "fix-broken.camel.yaml"
def fb_state(fixed):
    onexc = r"""- onException:
    exception:
      - java.lang.IllegalArgumentException
""" + ("""    handled:
      constant: "true"
""" if fixed >= 3 else "") + r"""    steps:
      - log:
          message: "Order ${variable.orderId} rejected: ${exception.message}"
      - marshal:
          json:
            library: Jackson
      - to:
          uri: file
          parameters:
            directoryName: rejects
            fileName: "${file:name}"

"""
    provider = r"""- route:
    id: provider
    from:
      uri: file
      parameters:
        directoryName: samples
        noop: true
        sortBy: "file:name"
      steps:
        - to:
            uri: file
            parameters:
              directoryName: inbox

"""
    intake = r"""- route:
    id: intake
    from:
      uri: file
      parameters:
        directoryName: inbox
        include: ".*\\.json"
        move: done
        moveFailed: failed
        sortBy: "file:name"
      steps:
        - unmarshal:
            json:
              library: Jackson
        - setVariable:
            name: orderId
            expression:
              jsonpath:
                expression: """ + ('"$.orderId"' if fixed >= 1 else '"$.order.id"') + r"""
        - log:
            message: "Order ${variable.orderId} accepted"
        - filter:
            expression:
              groovy:
                expression: "!body.total.isBigDecimal()"
            steps:
              - throwException:
                  exceptionType: java.lang.IllegalArgumentException
                  message: "invalid total ${body[total]}"
        - to:
            uri: direct:reserve
        - choice:
            when:
              - expression:
                  simple:
                    expression: "${body[total]} > 100"
                steps:
                  - log:
                      message: "Large order ${variable.orderId}: ${body[total]} EUR"
            otherwise:
              steps:
                - log:
                    message: "Order ${variable.orderId}: ${body[total]} EUR"

"""
    reserve = r"""- route:
    id: reserve
    from:
      uri: direct:reserve
      steps:
        - to:
            uri: direct:stock-check
""" + ("""            variableReceive: stockAnswer
""" if fixed >= 2 else "") + r"""        - log:
            message: "Reserved ${variable.orderId} for ${body[customer]}: """ + ("${variable.stockAnswer}" if fixed >= 2 else "${body}") + r""""

- route:
    id: stock-service
    from:
      uri: direct:stock-check
      steps:
        - setBody:
            expression:
              constant:
                expression: "reserved"

"""
    returns = r"""- route:
    id: returns
    from:
      uri: file
      parameters:
        directoryName: returns
        noop: true
        include: """ + (r'"ret-.*\\.json"' if fixed >= 4 else r'"return-.*\\.json"') + r"""
      steps:
        - unmarshal:
            json:
              library: Jackson
        - log:
            message: "Return ${body[returnId]} for ${body[orderId]} received"
"""
    return onexc + provider + intake + reserve + returns
EXAMPLES.append({
    "name": "fail-well-fix-broken", "route_file": FB, "props_file": "application.properties", "wait_seconds": 10,
    "seed": "fail-well-fix-broken", "steps_dir": NEW, "clear_dirs": ["inbox", "rejects"],
    "initial": {FB: fb_state(0), "application.properties": DATA_DIR + "inbox,rejects\n"},
    "steps": [
        {"request": "No order gets accepted: every order file ends in inbox/failed, and the integration logs an error for each. Find the cause and fix it, so each order logs \"Order <orderId> accepted\" again.",
         "check": {"log_regex": ["Order ORD-1001 accepted", "Order ORD-1002 accepted", "Order ORD-1003 accepted"], "errors_ok": True},
         "reference": {FB: fb_state(1)}},
        {"request": "Now the reservation fails: after the stock check the integration logs an error for each order, and no order gets to the \"Large order\" or \"Order <orderId>: <total> EUR\" line. Fix it, so each order logs \"Reserved <orderId> for <customer>: <the answer of the stock check>\" and then goes on as the order it was.",
         "check": {"log_regex": ["Reserved ORD-1001 for C-482: reserved", "Large order ORD-1001: 250\\.00 EUR", "Order ORD-1002: 49\\.90 EUR",
                                 "Large order ORD-1003: 1200\\.00 EUR"], "errors_ok": True},
         "reference": {FB: fb_state(2)}},
        {"request": "ORD-1004 has an invalid total. It is logged as rejected and written to rejects/, but the integration also logs it as a failed exchange with a stack trace, and its file ends in inbox/failed. A rejected order is a normal outcome here: keep the reject, without the failure.",
         "check": {"log_regex": "Order ORD-1004 rejected: invalid total N/A", "files": {"rejects/order-1004.json": "ORD-1004"}},
         "reference": {FB: fb_state(3)}},
        {"request": "The return files in returns/ are never processed: there is no log line and no error for them. Find out why and fix it, so each return logs \"Return <returnId> for <orderId> received\".",
         "check": {"log_regex": ["Return RET-501 for ORD-1001 received", "Return RET-502 for ORD-1003 received"]},
         "reference": {FB: fb_state(4)}},
    ]})


def write_project(ex):
    d = os.path.join(PROJECTS, ex["name"])
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    if ex.get("seed"):
        src = os.path.join(SEEDS, ex["seed"])
        for item in os.listdir(src):
            if item in ex.get("exclude_seeds", []):
                continue
            s = os.path.join(src, item)
            (shutil.copytree if os.path.isdir(s) else shutil.copy2)(s, os.path.join(d, item))
    for name, content in ex["initial"].items():
        os.makedirs(os.path.dirname(os.path.join(d, name)) or d, exist_ok=True)
        with open(os.path.join(d, name), "w") as f:
            f.write(content)


def main():
    os.makedirs(STEPS_DIR, exist_ok=True)
    only = sys.argv[1] if len(sys.argv) > 1 else None
    for ex in EXAMPLES:
        if only and ex["name"] != only:
            continue
        steps = []
        for i, s in enumerate(ex["steps"], 1):
            steps.append({"id": i, "request": s["request"], "check": s["check"], "reference": s["reference"], **({"restart": True} if s.get("restart") else {})})
        cfg = {"project": "stepwise-ladder/" + ex["name"], "route_file": ex["route_file"], "props_file": ex["props_file"],
               "wait_seconds": ex["wait_seconds"], "source_dir": True, "seed": ex.get("seed"), "exclude_seeds": ex.get("exclude_seeds", []),
               "initial": ex["initial"], "steps": steps}
        if ex.get("infra"):
            # services the example needs, started with `camel infra run` before the app (the sql example's postgres)
            cfg["infra"] = ex["infra"]
        if ex.get("infra_seed"):
            # {service: folder under seed/}: the files a service serves (the batches on the SFTP server), started in a
            # fresh copy of the folder in every pass; the server_files checks read them there
            cfg["infra_seed"] = ex["infra_seed"]
        if ex.get("clear_dirs"):
            # output folders the checkpoint of a failed step empties
            cfg["clear_dirs"] = ex["clear_dirs"]
        if ex.get("checkpoint_requests"):
            # HTTP requests the checkpoint sends when it resets a step: the state of a service the files do not hold
            cfg["checkpoint_requests"] = ex["checkpoint_requests"]
        if ex.get("peer"):
            cfg["peer"] = {"project": ex["peer"]["project"], "name": ex["peer"]["name"]}
            pd = os.path.join(HERE, ex["peer"]["project"])
            shutil.rmtree(pd, ignore_errors=True)
            shutil.copytree(os.path.join(SEEDS, ex["peer"]["seed"]), pd)
        steps_dir = os.path.join(HERE, ex["steps_dir"]) if ex.get("steps_dir") else STEPS_DIR
        os.makedirs(steps_dir, exist_ok=True)
        with open(os.path.join(steps_dir, ex["name"] + ".json"), "w") as f:
            json.dump(cfg, f, indent=1)
        write_project(ex)
        print(f"{ex['name']}: {len(steps)} steps, project stepwise-ladder/{ex['name']}")


if __name__ == "__main__":
    main()
