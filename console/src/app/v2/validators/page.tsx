import { SAMPLE_AGENT, SAMPLE_POLICY } from "@/lib/sample-specs";
import { ValidatorClient } from "./validator-client";

export default function ValidatorsPage() {
  return (
    <ValidatorClient
      initialAgent={JSON.stringify(SAMPLE_AGENT, null, 2)}
      initialPolicy={JSON.stringify(SAMPLE_POLICY, null, 2)}
    />
  );
}
