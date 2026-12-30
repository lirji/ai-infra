package ai.nexus;

import java.security.Principal;
import java.util.Set;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;
import static ai.nexus.AccessChecks.require;

/** 只提供财务汇总，任务原文、用户引用和人工处理明细留在各自的受限来源。 */
@RestController
public class TaskValueApi {
    private static final Set<String> REASONS=Set.of("LABOR_UNVERIFIED","HANDLING_GAP","COST_GAP",
            "DELIVERY_UNVERIFIED","OUTCOME_OR_STEP_GAP","FINANCE_GAP","EXPENSE_GAP","ALLOCATION_GAP",
            "QUALITY_GAP","CRITICAL_ERROR","CONTROL_MISSING","INVESTMENT_GAP","LABOR_RATE_GAP",
            "LEGACY_RECALC_REQUIRED");
    private final AuthorizationService auth;
    private final TaskValueMapper values;

    private final ObjectMapper json;

    TaskValueApi(AuthorizationService auth, TaskValueMapper values, ObjectMapper json) {
        this.json=json;
        this.auth=auth;
        this.values=values;
    }

    /** 不传版本时读取最新一次复核，最新 HOLD 不回落到历史结果。 */
    @GetMapping(value="/admin/v1/projects/{p}/ops/billing/task-costs/value",produces=MediaType.APPLICATION_JSON_VALUE)
    public ResponseEntity<ObjectNode> value(Principal user, @PathVariable int p, @RequestParam String app,
            @RequestParam long start, @RequestParam long end, @RequestParam String basis,
            @RequestParam(required=false) String version) throws java.io.IOException {
        auth.permit(user,p,AuthorizationService.Action.BILLING,false);
        require(app.matches("[a-zA-Z0-9_.:-]{1,128}") && start>=0 && end>start && end-start<=31L*86400
                && "confirmed".equals(basis) && (version==null || version.matches("[a-f0-9]{64}")),HttpStatus.BAD_REQUEST);
        String value=values.readValue(p,user.getName(),app,start,end,version);
        require(value!=null,HttpStatus.FORBIDDEN);
        require(!value.isEmpty(),HttpStatus.NOT_FOUND);
        var report = json.readValue(value,ObjectNode.class);
        report.retain("schema","calculator","version","windowVersion","definitionRevision","decision","reasonCodes",
                "knownUsd","usdPerSolved","counts","assistedSeconds","usdPerAiOnly","aiDirectNano","actualNano",
                "netNano","roi","revision","cutoff","economics");
        if (report.get("economics") instanceof ObjectNode economics) {
            economics.retain("costPerResolutionUsd","baselineNano","severe","severePerThousand","aiOnlyRate",
                    "reopenRate","knownExpensesNano","poolCount","shareCount");
            if (economics.get("knownExpensesNano") instanceof ObjectNode amounts)
                amounts.retain("TOOLS","INFRA","KNOWLEDGE","REWORK","SYSTEM","LOSS");
        }
        if (report.get("counts") instanceof ObjectNode counts) {
            counts.retain("tasks","aiOnly","assistedSolved","human","reopened","observed","unknown","steps",
                    "matureSolved","matureUnsolved","immatureOrMissing","unattributed");
        }
        // 老版本缺少轮次和人时校验。保留原账和金额，但不让历史查询重新展示失真的收益。
        if (!java.util.Set.of("episode-2","episode-3","episode-4").contains(report.path("calculator").asText())) {
            report.remove("economics");
            report.put("decision","HOLD");
            report.putArray("reasonCodes").add("LEGACY_RECALC_REQUIRED");
            for (String field : java.util.List.of("assistedSeconds","usdPerAiOnly","aiDirectNano","actualNano","netNano","roi"))
                report.putNull(field);
            if (report.get("counts") instanceof ObjectNode counts)
                for (String field : java.util.List.of("aiOnly","assistedSolved","unknown")) counts.putNull(field);
        }
        validateProjection(report);
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(report);
    }

    // 仅保留键名不能阻止嵌套载荷。形状异常时整版停读，避免把错误金额当成零或泄漏原文。
    private static void validateProjection(ObjectNode report) {
        var names=report.fieldNames();
        while (names.hasNext()) {
            var key=names.next();
            var value=report.get(key);
            switch (key) {
                case "schema" -> require("task-value-report/1".equals(value.asText()),HttpStatus.NOT_FOUND);
                case "calculator" -> require(value.asText().matches("episode-[1-4]"),HttpStatus.NOT_FOUND);
                case "definitionRevision" -> require(value.isTextual() && value.asText().matches("[a-zA-Z0-9_.:-]{1,128}"),HttpStatus.NOT_FOUND);
                case "version","windowVersion" -> require(value.isTextual() && value.asText().matches("[a-f0-9]{64}"),HttpStatus.NOT_FOUND);
                case "decision" -> require(Set.of("HOLD","REVIEW").contains(value.asText()),HttpStatus.NOT_FOUND);
                case "reasonCodes" -> {
                    require(value.isArray(),HttpStatus.NOT_FOUND);
                    for (var code:value) require(REASONS.contains(code.asText()),HttpStatus.NOT_FOUND);
                }
                case "counts" -> {
                    require(value.isObject(),HttpStatus.NOT_FOUND);
                    for (var count:value) require(count.isNull() || count.isIntegralNumber(),HttpStatus.NOT_FOUND);
                }
                case "economics" -> {
                    require(value.isObject(),HttpStatus.NOT_FOUND);
                    var fields=value.fieldNames();
                    while (fields.hasNext()) {
                        var field=fields.next();
                        var metric=value.get(field);
                        if (field.equals("knownExpensesNano")) {
                            require(metric.isObject(),HttpStatus.NOT_FOUND);
                            for (var amount:metric) requireAmount(amount);
                        } else requireAmount(metric);
                    }
                }
                default -> requireAmount(value);
            }
        }
    }

    private static void requireAmount(com.fasterxml.jackson.databind.JsonNode value) {
        require(value.isNull() || value.isNumber() || (value.isTextual() &&
                value.asText().matches("-?[0-9]{1,80}([.][0-9]{1,80})?([Ee][+-]?[0-9]{1,3})?")),HttpStatus.NOT_FOUND);
    }
}
