import { expect, test } from "@playwright/test";
import { screenTests, type Screen } from "amy-suite-testing/testing";

const SCREENS: Screen[] = [
  { name: "graph", path: "/graph" },
  { name: "list", path: "/list" },
  { name: "questions", path: "/questions" },
  { name: "activity", path: "/activity" },
  { name: "settings", path: "/settings" },
];

screenTests(test, expect, SCREENS);
