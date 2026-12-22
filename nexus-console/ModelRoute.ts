export type Model = { id: string; model: string; provider: string; created: string };
export type Route = Model & {
  revision: number;
  percent: number;
  baseline: number | null;
  stable: string | null;
  stable_id: string | null;
  automatic: boolean;
  window?: {samples: number; failures: number}; recovery?:{required:number;threshold:number};
};
