// SPDX-License-Identifier: GPL-2.0
/*
 * TI TUSB4020B USB hub strapped for configuration over SMBus.
 *
 * Strapped this way the hub sets cfgActive in its Device Status and Command
 * register when it leaves reset and does not connect on its upstream port
 * until the SMBus host clears the bit, which is done by writing 1 to it.
 * This driver keeps the hub's reset defaults and declares the configuration
 * finished, at probe and again on resume.
 */
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/pm.h>

#define TUSB4020_DEV_STATUS_CMD		0xf8
#define TUSB4020_CFG_ACTIVE		BIT(0)

static int tusb4020_release(struct i2c_client *client)
{
	int ret;

	ret = i2c_smbus_write_byte_data(client, TUSB4020_DEV_STATUS_CMD,
					TUSB4020_CFG_ACTIVE);
	if (ret)
		dev_err(&client->dev, "configuration not declared finished: %d\n", ret);
	return ret;
}

static int tusb4020_probe(struct i2c_client *client)
{
	int ret = tusb4020_release(client);

	if (!ret)
		dev_info(&client->dev, "configuration finished, hub released to its upstream port\n");
	return ret;
}

static int tusb4020_resume(struct device *dev)
{
	return tusb4020_release(to_i2c_client(dev));
}

static DEFINE_SIMPLE_DEV_PM_OPS(tusb4020_pm_ops, NULL, tusb4020_resume);

static const struct of_device_id tusb4020_of_match[] = {
	{ .compatible = "ti,tusb4020b" },
	{ }
};
MODULE_DEVICE_TABLE(of, tusb4020_of_match);

static struct i2c_driver tusb4020_driver = {
	.driver = {
		.name = "tusb4020-smbus",
		.of_match_table = tusb4020_of_match,
		.pm = pm_sleep_ptr(&tusb4020_pm_ops),
	},
	.probe = tusb4020_probe,
};
module_i2c_driver(tusb4020_driver);

MODULE_DESCRIPTION("TI TUSB4020B USB hub: SMBus configuration release");
MODULE_LICENSE("GPL");
