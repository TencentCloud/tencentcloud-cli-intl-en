Install
=======

Lite Version (Preview)
----------------------

TCCLI now offers a lightweight version with identical functionality and a significantly smaller footprint during use. Try it out with:

.. code-block:: sh

    pip install --pre tccli-intl-en

If you already have ``tccli-intl-en`` installed, add ``--upgrade`` to update to the lightweight version:

.. code-block:: sh

    pip install --pre --upgrade tccli-intl-en

If you need to roll back from the lightweight version to the standard version, uninstall the lightweight version first and then reinstall the standard version:

.. code-block:: sh

    pip uninstall tccli-intl-en
    pip install tccli-intl-en

Standard Version
----------------

.. code-block:: sh

    pip install tccli-intl-en
    complete -C 'tccli_completer' tccli

Configure
=========

.. code-block:: sh

    $  tccli configure
    TencentCloud API secretId [*abcd]:<YOUR_SECRET_ID>
    TencentCloud API secretKey [*abcd]:<YOUR_SECRET_KEY>
    region: ap-guangzhou
    output[json]:

SecretId: Cloud API key SecretId. SecretIKey: Cloud API key SecretKey. Region: Tencent Cloud services region. Please move to the corresponding product page to get the available region. Output: optional parameter, request return packet output format, support [ Json table text] three formats, default is json. For more information, please perform tccli configure help view.

Note: if the environment variable defines the relevant configuration, it takes precedence over the configuration file. They are TENCENTCLOUD. \_ SECRET \_ ID,TENCENTCLOUD \_ SECRET \_ KEY,TENCENTCLOUD \_ REGION .

OAuth Login
===========

Obtain temporary credentials via browser authorization, no need to configure keys manually.

.. code-block:: sh

    tccli auth login

On a machine without a browser, open the URL printed in the terminal on another device and enter the verification code:

.. code-block:: sh

    tccli auth login --browser no

Verify with ``tccli cvm DescribeRegions`` afterwards. See `Obtaining Credentials Through Browser Authorization <https://intl.cloud.tencent.com/document/product/1013/64709>`_.

SSO Login
=========

After obtaining the Identity Center user login URL, configure and log in:

.. code-block:: sh

    tccli sso configure --url <user-login-url>
    tccli sso login

Specify account and role with ``--uin`` / ``--rolename``, or isolate credentials with ``--profile <name>``:

.. code-block:: sh

    tccli sso login --uin <account-id> --rolename <role-name> --profile <name>

See `Log in using TCCLI <https://www.tencentcloud.com/document/product/1031/67855>`_.

Usage
=====

.. code-block:: sh

    tccli cvm RunInstances --InstanceChargeType POSTPAID_BY_HOUR --Placement '{"Zone":"ap-guangzhou-2"}' --InstanceType S1.SMALL1 --ImageId img-8toqc6s3 --SystemDisk '{"DiskType":"CLOUD_BASIC", "DiskSize":50}' --InternetAccessible '{"InternetChargeType":"TRAFFIC_POSTPAID_BY_HOUR","InternetMaxBandwidthOut":10,"PublicIpAssigned":true}' --InstanceCount 1 --InstanceName TCCLI-TEST --LoginSettings '{"Password":"P1easeChange1t@"}' --HostName TCCLI-HOST-NAME1


Note: If a parameter is not a basic type (number or string), you need to specify a json string format. For example, above parameter `Placement` is a dictionary object, so its format is a quoted json string `'{"Zone":"ap-guangzhou-2"}'`. For list type parameter, such as `SecurityGroupIds`, its format is a quoted json string like `["sg-1q2w3e4r"]`.

Compliance Notice
=================

Please prioritize using the ​default domain names configured in the SDK for each product. If using other domains, note that ​overseas domains may pose ​data compliance risks.
