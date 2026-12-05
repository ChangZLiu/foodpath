import AxeBuilder from '@axe-core/playwright';
import { expect, Page, test } from '@playwright/test';

async function axe(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).exclude('.leaflet-container').analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(', ')}`)).toEqual([]);
}

test('main flow', async ({ page }) => {
  await page.goto('/chat?fast=1&now=2026-10-15T10:30');
  await axe(page);
  await page.getByRole('button', { name: 'I need food today' }).click();
  await page.getByRole('button', { name: 'No', exact: true }).click();
  await axe(page);
  await page.getByRole('button', { name: 'Diabetes' }).click();
  await page.getByRole('link', { name: /See your plan/ }).click();
  await expect(page.getByRole('heading', { name: 'Your steps' })).toBeVisible();
  await axe(page);
  await page.getByRole('button', { name: "It's closed" }).click();
  await expect(page.getByRole('region', { name: 'What changed' })).toContainText('Mass Ave');
  await axe(page);
  await page.getByRole('link', { name: 'Save or share' }).click();
  await expect(page.getByRole('article', { name: 'Action card' })).not.toContainText('Diabetes');
  await axe(page);
  await page.getByRole('link', { name: 'Map', exact: true }).click();
  await expect(page.getByText('Showing downtown Indianapolis.')).toBeVisible();
  await expect(page.locator('.fa-marker').first()).toBeVisible();
  await expect(page.getByText('In your plan')).toBeVisible();
  await axe(page);
});
