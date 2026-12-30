// SPDX-License-Identifier: GPL-2.0
/*
 * K706 / Linux 6.12 lab, not for installation on devices.
 * Original SharkL5Pro DT identifiers, ACK sprd PLL/mux/gate operations.
 * Layout: drivers/clk/sprd/ums512-clk.c and the corresponding vendor
 * sharkl5pro-clk.c and clock/sprd,sharkl5pro-clk.h (ADT1061).
 * In particular, upstream PMU numbering does not match this runtime DT.
 */
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include "common.h"
#include "composite.h"
#include "gate.h"
#include "mux.h"
#include "pll.h"

static bool lab;
module_param(lab, bool, 0400);
MODULE_PARM_DESC(lab, "Opt in only inside the K706 direct Linux lab");

/* PMU[0] is the DT's device dependency, not RPLL's signal parent. */
static SPRD_PLL_SC_GATE_CLK(isp_gate, "isppll-gate", "ext-26m", 0x8c,
			     0x1000, BIT(0), CLK_IGNORE_UNUSED, 0, 240);
static SPRD_PLL_SC_GATE_CLK(rpll_gate, "rpll-gate", "ext-26m", 0xac,
			     0x1000, BIT(0), CLK_IGNORE_UNUSED, 0, 240);
static SPRD_SC_GATE_CLK(apb_reg, "apb-reg-eb", "ext-26m", 0,
			0x1000, BIT(4), CLK_IGNORE_UNUSED, 0);
static SPRD_SC_GATE_CLK(emmc_eb, "emmc-eb", "ext-26m", 0,
			0x1000, BIT(25), 0, 0);

/* UARTs become probeable when AP registers. Do not leave them clockless. */
static SPRD_SC_GATE_CLK(uart0_eb, "uart0-eb", "ext-26m", 0,
			0x1000, BIT(14), CLK_IGNORE_UNUSED, 0);
static SPRD_SC_GATE_CLK(uart1_eb, "uart1-eb", "ext-26m", 0,
			0x1000, BIT(15), CLK_IGNORE_UNUSED, 0);
static SPRD_SC_GATE_CLK(uart2_eb, "uart2-eb", "ext-26m", 0,
			0x1000, BIT(16), CLK_IGNORE_UNUSED, 0);
static const char * const uart_parents[] = {
	"ext-26m", "twpll-48m", "twpll-51m2", "twpll-96m",
};
static SPRD_COMP_CLK(uart0, "ap-uart0-clk", uart_parents, 0x28, 0, 2, 8, 3, 0);
static SPRD_COMP_CLK(uart1, "ap-uart1-clk", uart_parents, 0x2c, 0, 2, 8, 3, 0);
static SPRD_COMP_CLK(uart2, "ap-uart2-clk", uart_parents, 0x30, 0, 2, 8, 3, 0);

static const u64 bias[] = { 7, 0, 0, 900000000, 1100000000, 1300000000,
			     1500000000, 1600000000 };
static const struct clk_bit_field fields[PLL_FACT_MAX] = {
	[PLL_LOCK_DONE] = { 18, 1 },
	[PLL_DIV_S] = { 0, 1 },
	[PLL_MOD_EN] = { 67, 1 },
	[PLL_SDM_EN] = { 1, 1 },
	[PLL_IBIAS] = { 2, 3 },
	[PLL_N] = { 5, 11 },
	[PLL_NINT] = { 55, 7 },
	[PLL_KINT] = { 32, 23 },
	[PLL_POSTDIV] = { 77, 1 },
};
static SPRD_PLL_WITH_ITABLE_K_FVCO(rpll, "rpll", "ext-26m", 0, 3,
				   bias, fields, 240, 1000, 1000, 1, 750000000);

/* Keep all selector indices. Do not manufacture clocks for missing parents. */
static const char * const sdio_parents[] = {
	"ext-1m", "ext-26m", "twpll-307m2", "twpll-384m", "rpll", "lpll-409m6",
};
static SPRD_MUX_CLK(emmc_2x, "emmc-2x", sdio_parents, 0x90, 0, 3,
		    CLK_GET_RATE_NOCACHE | CLK_SET_RATE_NO_REPARENT);

/* CCF consumes hw.init. Copy each template before registration so deferred
 * probe and unbind cannot destroy the originals. Never publish NULL clocks.
 */
struct entry {
	unsigned int id;
	const void *template;
	size_t bytes, offset;
};
#define ENTRY(num, clk) { num, &(clk), sizeof(clk), offsetof(typeof(clk), common) }
static const struct entry pmu[] = { ENTRY(0, isp_gate), ENTRY(6, rpll_gate), {} };
static const struct entry g3[] = { ENTRY(0, rpll), {} };
static const struct entry apb[] = {
	ENTRY(4, apb_reg), ENTRY(14, uart0_eb), ENTRY(15, uart1_eb),
	ENTRY(16, uart2_eb), ENTRY(25, emmc_eb), {}
};
static const struct entry ap[] = {
	ENTRY(2, uart0), ENTRY(3, uart1), ENTRY(4, uart2), ENTRY(21, emmc_2x), {}
};

struct provider {
	const struct entry *entries;
	struct sprd_clk_desc desc;
};

static struct clk_hw *lookup(struct of_phandle_args *args, void *data)
{
	struct provider *p = data;
	unsigned int i;

	if (args->args_count != 1)
		return ERR_PTR(-EINVAL);
	for (i = 0; i < p->desc.num_clk_clks; ++i)
		if (args->args[0] == p->entries[i].id)
			return &p->desc.clk_clks[i]->hw;
	return ERR_PTR(-ENOENT);
}

static int k706_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	const struct entry *table = device_get_match_data(dev);
	struct provider *p;
	unsigned int n = 0, i;
	int err;

	if (!lab || !of_machine_is_compatible("sprd,ums512") || !table)
		return -ENODEV;
	if (table == ap) {
		/* The AP mux bank's DT dependency is apb-reg-eb, not eMMC EB. */
		struct clk *access = devm_clk_get_enabled(dev, NULL);

		if (IS_ERR(access))
			return dev_err_probe(dev, PTR_ERR(access), "AP register gate\n");
	}
	while (table[n].template)
		++n;
	p = devm_kzalloc(dev, sizeof(*p), GFP_KERNEL);
	if (!p)
		return -ENOMEM;
	p->entries = table;
	p->desc.num_clk_clks = n;
	p->desc.clk_clks = devm_kcalloc(dev, n, sizeof(*p->desc.clk_clks), GFP_KERNEL);
	if (!p->desc.clk_clks)
		return -ENOMEM;
	for (i = 0; i < n; ++i) {
		void *copy = devm_kmemdup(dev, table[i].template, table[i].bytes, GFP_KERNEL);

		if (!copy)
			return -ENOMEM;
		p->desc.clk_clks[i] = copy + table[i].offset;
	}
	err = sprd_clk_regmap_init(pdev, &p->desc);
	if (err)
		return dev_err_probe(dev, err, "clock register map\n");
	if (table == g3) {
		u32 ctrl;

		/* No publication if the handoff failed. Never program a rate here. */
		err = regmap_read_poll_timeout(p->desc.clk_clks[0]->regmap, 0,
					       ctrl, ctrl & BIT(18), 20, 2000);
		if (err)
			return dev_err_probe(dev, err, "RPLL did not lock\n");
	}
	for (i = 0; i < n; ++i) {
		struct clk_hw *hw = &p->desc.clk_clks[i]->hw;

		err = devm_clk_hw_register(dev, hw);
		if (err)
			return dev_err_probe(dev, err, "CCF id %u\n", table[i].id);
		if (table == g3) {
			unsigned long hz = clk_hw_get_rate(hw);

			if (!hz || !clk_hw_get_parent(hw))
				return dev_err_probe(dev, -EINVAL, "invalid RPLL parent or rate\n");
			dev_info(dev, "RPLL CCF rate %lu Hz\n", hz);
		}
	}
	return devm_of_clk_add_hw_provider(dev, lookup, p);
}

static const struct of_device_id k706_ids[] = {
	{ .compatible = "sprd,sharkl5pro-pmu-gate", .data = pmu },
	{ .compatible = "sprd,sharkl5pro-g3-pll", .data = g3 },
	{ .compatible = "sprd,sharkl5pro-apapb-gate", .data = apb },
	{ .compatible = "sprd,sharkl5pro-ap-clk", .data = ap },
	{}
};

/* Intentionally no modalias autoload. The disposable initrd loads this explicitly. */
static struct platform_driver k706_lab_clocks = {
	.probe = k706_probe,
	.driver = {
		.name = "k706-clock-lab",
		.of_match_table = k706_ids,
	},
};
module_platform_driver(k706_lab_clocks);
MODULE_DESCRIPTION("K706 direct Linux lab, sparse SharkL5Pro eMMC clock providers");
MODULE_LICENSE("GPL v2");
