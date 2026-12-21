import {usePageCursor} from "./usePageCursor";
import {useState} from "react";
import {Alert,Button,Modal,Select,Space,Spin} from "antd";
import {useQuery} from "@tanstack/react-query";
import axios from "axios";
import {grid,type Row} from "./OperationsTable";

export default function BillingLines({
  base,
  auth,
  span,
  start,
  close,
}: {
  base: string;
  auth: string;
  span: string;
  start: string;
  close: () => void;
}) {
  const [filter, change] = useState("ALL");
  const {page, cursor, go} = usePageCursor(JSON.stringify([base, span, start, filter]));
  const q = useQuery<{ rows: Row[]; more: boolean; next?: string }>({
    queryKey: ["billing-lines", base, span, start, filter, page, cursor],
    queryFn: async ({ signal }) =>
      (
        await axios.get(base + "/ops/billing/lines", {
          signal,
          headers: { Authorization: auth, "X-Nexus": "console" },
          params: { span, start, filter, page, cursor },
          timeout: 6000,
        })
      ).data,
  });
  return (
    <Modal
      open
      width={960}
      title={
        start +
        " 起 · " +
        { day: "日报", week: "周报", month: "月报" }[span] +
        "明细"
      }
      onCancel={close}
      footer={null}
    >
      <p>仅展示已知金额。缺账单、缺估算或存在待核用量的明细均归为资料不全。</p>
      <Space wrap>
        <Select
          aria-label="对账状态"
          style={{ width: 150 }}
          value={filter}
          onChange={(v) => {
            change(v);
          }}
          options={[
            { value: "ALL", label: "全部明细" },
            { value: "EXCEPTION", label: "仅异常" },
            { value: "INCOMPLETE", label: "资料不全" },
            { value: "DIFFERENCE", label: "金额不符" },
          ]}
        />
        <Button
          disabled={page <= 1 || q.isFetching}
          onClick={() => go(page - 1)}
        >
          上一页
        </Button>
        第 {page} 页
        <Button
          disabled={!q.data?.more || q.isFetching}
          onClick={() => go(page + 1, q.data?.next)}
        >
          下一页
        </Button>
      </Space>
      {q.isError ? (
        <Alert
          message="明细读取失败"
          action={<Button onClick={() => q.refetch()}>重试</Button>}
        />
      ) : q.data ? (
        grid(
          q.data.rows.map((r) => ({ ...r, invoice: r.usd })),
          "billed model kind estimate invoice delta unresolved status",
        )
      ) : (
        <Spin />
      )}
    </Modal>
  );
}
