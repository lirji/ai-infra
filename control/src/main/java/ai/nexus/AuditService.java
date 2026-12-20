package ai.nexus;

import java.util.*;
import java.security.Principal;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import static ai.nexus.AccessChecks.require;

/** 审计和策略版本在调用方事务中一次提交。 */
@Service
public class AuditService {
    private final Store db;
    AuditService(Store db){this.db=db;}

    @Transactional(propagation=org.springframework.transaction.annotation.Propagation.MANDATORY)
    public long record(int project,Principal user,String action,String target){
        return db.change(project,user.getName(),action,target);
    }
}
