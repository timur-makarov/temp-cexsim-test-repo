// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "../src/aa/EntryPoint.sol";
import "../src/aa/SimpleAccountFactory.sol";
import "../src/aa/VerifyingPaymaster.sol";

contract DeployAAScript {
    struct AADeploymentResult {
        address entryPoint;
        address accountFactory;
        address paymaster;
    }

    function run(address owner) external payable returns (AADeploymentResult memory result) {
        EntryPoint entryPoint = new EntryPoint();
        SimpleAccountFactory factory = new SimpleAccountFactory(entryPoint);
        VerifyingPaymaster paymaster = new VerifyingPaymaster(entryPoint, owner, owner);

        // Deposit initial gas sponsorship into entrypoint
        if (msg.value > 0) {
            paymaster.deposit{value: msg.value}();
        }

        result = AADeploymentResult({
            entryPoint: address(entryPoint),
            accountFactory: address(factory),
            paymaster: address(paymaster)
        });
    }
}
